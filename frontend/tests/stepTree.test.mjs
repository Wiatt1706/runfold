import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'vite'

const server = await createServer({ configFile: false, optimizeDeps: { noDiscovery: true }, server: { middlewareMode: true, hmr: false } })
const tree = await server.ssrLoadModule('/src/components/WorkflowEditor/stepTree.ts')
const { editorContext, prepareEdit, resolveStepNames } = await server.ssrLoadModule('/src/components/WorkflowEditor/editorCommands.ts')
await server.close()

const step = (id, type = 'wait') => ({ id, type, params: {}, children: [], else_children: [] })
const branch = { ...step('if', 'condition_if'), children: [step('a')], else_children: [step('b')] }
const steps = [branch, step('end')]

test('folding only affects visibility, both branches contribute to totals and references', () => {
  assert.deepEqual(tree.collectAllStepIds(steps), ['if', 'a', 'b', 'end'])
  assert.deepEqual(tree.collectContainerIds(steps), ['if'])
  assert.deepEqual(tree.flattenVisibleStepIds(steps, new Set(['if']), false), ['if', 'end'])
  assert.deepEqual(tree.collectFoldedSummary(branch), {
    total: 2, thenCount: 1, elseCount: 1, nestedContainers: 0, dotColors: [],
  })
  const call = id => ({ ...step(id, 'call_workflow'), params: { workflow_id: 'sub' } })
  const nested = { ...branch, children: [call('x')], else_children: [call('y')] }
  assert.deepEqual(tree.countWorkflowReferences([{ steps: [nested] }]), { sub: 2 })
})

test('line numbers include waits and remain stable across folds', () => {
  const numbers = collapsedIds => tree.buildFlattenedFlowRows({
    steps, collapsedIds, expandedSubWfStepIds: new Set(), allWorkflows: [], currentWorkflowId: 'local',
  }).rows.filter(row => row.kind === 'step').map(row => row.lineNumber)
  assert.deepEqual(numbers(new Set()), [1, 2, 3, 4])
  assert.deepEqual(numbers(new Set(['if'])), [1, 4])
})

test('branch folds keep sibling numbers stable and revealing a breakpoint opens only its path', () => {
  const primary = tree.branchKey('if', 'children')
  const alternative = tree.branchKey('if', 'else_children')
  const nested = [{ ...branch, children: [{ ...step('inner', 'step_group'),
    children: [{ ...step('target'), breakpoint: true }] }] }]
  const rows = collapsedIds => tree.buildFlattenedFlowRows({
    steps: nested, collapsedIds, expandedSubWfStepIds: new Set(), allWorkflows: [], currentWorkflowId: 'local',
  }).rows
  const folded = rows(new Set([primary]))
  assert.deepEqual(folded.filter(r => r.kind === 'step').map(r => r.lineNumber), [1, 4])
  assert.deepEqual(tree.collectBreakpoints(nested), ['target'])
  const before = new Set(['if', primary, alternative, 'inner'])
  const opened = tree.revealStepPath(before, tree.findStepBreadcrumb(nested, 'target'))
  assert.deepEqual([...opened], [alternative])
  assert.equal(before.size, 4)
  assert.deepEqual(rows(opened).filter(r => r.kind === 'step').map(r => r.key), ['if', 'inner', 'target'])
})

test('editing a nested step only copies the changed path', () => {
  const updated = tree.updateStepInTree(steps, 'b', item => ({ ...item, breakpoint: true }))
  assert.equal(updated[0].else_children[0].breakpoint, true)
  assert.equal(updated[0].children, branch.children)
  assert.equal(updated[1], steps[1])
  assert.equal(tree.updateStepInTree(steps, 'unknown', () => null), steps)
  assert.equal(branch.else_children[0].breakpoint, undefined)
})

test('draft insertion and replacement preserve branch boundaries', () => {
  const draft = [step('x'), step('y')]
  const inserted = tree.applyDraft(steps, draft, 'b', false)
  assert.deepEqual(inserted[0].else_children.map(s => s.id), ['b', 'x', 'y'])
  assert.equal(inserted[0].children, branch.children)
  assert.deepEqual(tree.applyDraft(steps, draft, 'if', true), [...draft, steps[1]])
  assert.throws(() => tree.applyDraft(steps, draft, 'unknown', true))
})

test('command context omits names, secrets, comments and parameters', () => {
  assert.deepEqual(editorContext(steps, 'b'), { types: ['condition_if', 'wait', 'wait', 'wait'], selected: 3 })
})

test('command targets stay anchored after moving and inserting steps', () => {
  const result = prepareEdit(steps, [['before', 4, 2], ['insertWait', 2, 250], ['break', 3]])
  assert.equal(result.steps[0].children[0].id, 'end')
  assert.equal(result.steps[0].children[2].params.ms, 250)
  assert.equal(result.steps[0].else_children[0].breakpoint, true)
  assert.equal(result.focus, 'b')
  assert.equal(result.folds.get('if'), false)
  assert.equal(steps[0].else_children[0].breakpoint, undefined)
})

test('invalid batches fail atomically and block moving into a descendant', () => {
  assert.throws(() => prepareEdit(steps, [['disable', 2], ['times', 3, 4]]))
  assert.throws(() => prepareEdit(steps, [['before', 1, 2]]))
  assert.throws(() => prepareEdit(steps, [['delete', 1], ['rename', 2, 'x']]))
  assert.equal(steps[0].children[0].enabled, undefined)
})

test('range deletes include descendants once and preserve following lines', () => {
  const result = prepareEdit(steps, [['delete', 1], ['delete', 2], ['delete', 3]])
  assert.equal(result.destructive, true)
  assert.equal(result.summary.length, 1)
  assert.deepEqual(result.steps, [steps[1]])
})

test('folding and querying leave history untouched', () => {
  assert.equal(prepareEdit(steps, [['collapseAll']]).folds.get('if'), true)
  assert.equal(prepareEdit(steps, [['listWaits']]).steps, steps)
  assert.equal(prepareEdit(steps, [['undo']]).history, 'undo')
})

test('quoted references resolve locally and ambiguous names request a line', () => {
  const named = [{ ...step('1'), name: '保存' }, { ...step('2'), name: '校验' }]
  assert.equal(resolveStepNames('定位「校验」', named), '定位第2行')
  assert.equal(resolveStepNames('把「保存」改名为「校验」', named), '把第1行改名为「校验」')
  assert.throws(() => resolveStepNames('禁用「保存」', [...named, { ...step('3'), name: '保存' }]))
  assert.throws(() => resolveStepNames('定位「不存在」', named))
})

test('inline fixed waits preserve timing and skip breakpoints and smart waits', () => {
  const wait = {...step('delay'), enabled:true, delay_before_ms:20, params:{ms:500,smart_wait:false}}
  const next = {...step('click','web_click'),enabled:true,delay_before_ms:30}
  const input = [{...branch,children:[wait,next]}]
  const [link] = tree.stepLinks(input,wait,100)
  assert.equal(link.focus,'click')
  const output = link.apply()
  assert.equal(output[0].children.length,1)
  assert.equal(output[0].children[0].delay_before_ms,650)
  assert.equal(input[0].children.length,2)
  assert.equal(tree.stepLinks([wait,{...next,breakpoint:true}],wait,100).length,0)
  const smart = {...wait,params:{ms:1000,smart_wait:true}}
  assert.equal(tree.stepLinks([smart,next],smart,0).length,0)
  const chain = [{...smart, id:'smart'}, {...step('off'), enabled:false}, wait, next]
  assert.equal(tree.stepLinks(chain,wait,0).length,0)
  assert.equal(tree.optimizeWaitSteps(chain,100,'merge').steps,chain)
})

test('batch merge preserves nested branch timing, selection and untouched references', () => {
  const wait = { ...step('first'), enabled: true, params: { ms: 1000, smart_wait: false }, delay_before_ms: 10 }
  const next = { ...step('click', 'mouse_click'), enabled: true, delay_before_ms: 80 }
  const children = [wait, { ...wait, id: 'second', delay_after_ms: 0 }, next]
  const nested = { ...branch, enabled: true, children, else_children: [{ ...wait, id: 'end' }] }
  const source = [{ ...step('loop', 'loop_list'), enabled: true, children: [nested] }, next]
  const plan = tree.optimizeWaitSteps(source, 120, 'merge')
  const updated = plan.steps[0].children[0]
  assert.equal(plan.count, 2)
  assert.equal(plan.focus.get('first'), 'click')
  assert.equal(updated.children.length, 1)
  assert.equal(updated.children[0].delay_before_ms, 2220)
  assert.equal(updated.else_children, nested.else_children)
  assert.equal(next.delay_before_ms, 80)
  assert.equal(tree.optimizeWaitSteps(plan.steps, 120, 'merge').steps, plan.steps)
})

test('try_catch and wait_any rows, code ranges and wait guards work consistently', () => {
  const tryStep = {
    ...step('tc', 'try_catch'),
    enabled: true,
    children: [{ ...step('t1', 'log_message'), enabled: true }],
    else_children: [{ ...step('c1', 'log_message'), enabled: true }],
  }
  const waitAny = {
    ...step('wa', 'wait_any'),
    enabled: true,
    children: [{ ...step('cand1', 'ocr_click'), enabled: true }],
  }
  const rows = tree.buildFlattenedFlowRows({
    steps: [tryStep, waitAny],
    collapsedIds: new Set(),
    expandedSubWfStepIds: new Set(),
    allWorkflows: [],
    currentWorkflowId: 'local',
  }).rows
  assert.ok(rows.some(r => r.kind === 'branch_header' && r.label === '尝试执行 (Try)'))
  assert.ok(rows.some(r => r.kind === 'branch_header' && r.label === '异常补偿 (Catch)'))
  assert.ok(rows.some(r => r.kind === 'branch_header' && r.label.includes('竞态候选')))

  const code = [
    '# [1] 异常捕获  @af:tc',
    'try:',
    '    # [2] 日志  @af:t1',
    '    ctx.log("a")',
    'except Exception as _af_err:',
    '    ctx.vars["last_error"] = {"message": str(_af_err)}',
    '    # [3] 补偿  @af:c1',
    '    ctx.log("b")',
  ].join('\n')
  const ranges = tree.parseCodeStepRanges(code)
  assert.equal(ranges.get('tc').startLine, 1)
  assert.equal(ranges.get('tc').endLine, 8)
  assert.equal(tree.findStepAtCodeLine(ranges, 5)?.stepId, 'tc')

  const leadWait = { ...step('w0', 'wait'), enabled: true, params: { ms: 500, smart_wait: false }, delay_before_ms: 0 }
  assert.equal(tree.stepLinks([leadWait, tryStep], leadWait, 0).length, 0)
  assert.equal(tree.stepLinks([leadWait, waitAny], leadWait, 0).length, 0)
})

test('random alternatives stay independent while sequential steps inside them can be merged', () => {
  const wait = { ...step('w'), enabled: true, params: { ms: 900, smart_wait: false }, delay_before_ms: 0 }
  const click = { ...step('click', 'uia_click'), enabled: true, delay_before_ms: 10 }
  const group = { ...step('group', 'step_group'), enabled: true, children: [
    { ...wait, id: 'w2' }, { ...click, id: 'inner' },
  ] }
  const choices = [{ ...step('choice', 'random_choice'), enabled: true, children: [wait, click, group] }]
  assert.equal(tree.stepLinks(choices, wait, 0).length, 0)
  const plan = tree.optimizeWaitSteps(choices, 0, 'merge')
  assert.equal(plan.count, 1)
  assert.equal(plan.steps[0].children.length, 3)
  assert.equal(plan.steps[0].children[2].children[0].delay_before_ms, 910)
  assert.equal(plan.steps[0].children[0], wait)
  assert.equal(tree.optimizeWaitSteps(choices, 0, 'smart').steps[0].children[0], wait)
})

test('smart optimization preserves protected waits and existing tuning across branches', () => {
  const wait = { ...step('w'), enabled: true, name: '加载', params: { ms: 800, smart_wait: false }, delay_before_ms: 0 }
  const click = { ...step('click', 'uia_click'), enabled: true, delay_before_ms: 0 }
  const branch = { ...step('branch', 'condition_if'), enabled: true, else_children: [wait, click] }
  const smart = tree.optimizeWaitSteps([branch], 120, 'smart')
  assert.equal(smart.count, 1)
  assert.equal(smart.steps[0].else_children[0].name, '加载')
  assert.equal(smart.steps[0].else_children[0].params.smart_wait, true)
  assert.equal(wait.params.smart_wait, false)
  assert.equal(tree.optimizeWaitSteps(smart.steps, 120, 'smart').steps, smart.steps)
  for (const patch of [
    { comment: '留出时间' }, { enabled: false }, { breakpoint: true }, { retry_count: 1 },
    { params: { ...wait.params, min_ms: 0, max_ms: 1000 } },
    { params: { ...wait.params, smart_wait: true, max_wait_ms: 3500 } },
  ]) {
    const source = [{ ...wait, ...patch }, click, { ...branch, enabled: false }]
    for (const mode of ['smart', 'merge']) assert.equal(tree.optimizeWaitSteps(source, 120, mode).steps, source)
  }
})

test('suggestions only fill blank targets in the same branch', () => {
  const ready = {...step('ready','web_wait'),enabled:true,params:{selector:'#name'}}
  const fill = {...step('fill','web_input'),enabled:true}
  assert.equal(tree.stepLinks([ready,fill],fill,0)[0].apply()[1].params.selector,'#name')
  assert.equal(tree.stepLinks([{...branch,children:[ready],else_children:[fill]}],fill,0).length,0)
  assert.equal(tree.stepLinks([ready,fill],{...fill,params:{selector:'#existing'}},0).length,0)
  const read = {...step('read','web_extract'),enabled:true,params:{save_to:'name'}}
  assert.equal(tree.stepLinks([read,fill],fill,0)[0].apply()[1].params.text,'{{name}}')
})

test('pool references follow the correct nested pool and ignore other branches', () => {
  const fill = step('fill','text_input')
  const inner = {...step('inner','loop'), enabled:true, params:{loop_mode:'data_pool',pool_name:'lines'}, children:[fill]}
  const outer = {...step('outer','loop'), enabled:true, params:{loop_mode:'data_pool',pool_name:'orders'}, children:[inner]}
  assert.equal(tree.poolBinding([outer], 'fill', {name:'orders'}), 'loops.0.row')
  assert.equal(tree.poolBinding([outer], 'fill', {name:'lines'}), 'row')
  const pop = {...step('pop','pool_pop'),enabled:true,params:{pool_name:'orders',save_to:'order'}}
  assert.equal(tree.poolBinding([{...branch, children:[pop],else_children:[fill]}], 'fill', {name:'orders'}), '')
  assert.equal(tree.poolBinding([pop,fill], 'fill', {name:'orders'}), 'order')
})

test('switch_case renders dual lanes, parses match/case ranges, and blocks wait merge', () => {
  const c1 = { ...step('c1', 'log_message'), enabled: true, name: '分支一', params: { message: 'ok', case_value: 'OK' } }
  const d1 = { ...step('d1', 'log_message'), enabled: true, name: '兜底', params: { message: 'fallback' } }
  const sw = {
    ...step('sw1', 'switch_case'),
    enabled: true,
    name: '状态分流',
    params: { value: '{{status}}', op: 'equals', save_to: 'sw_hit' },
    children: [c1],
    else_children: [d1],
  }
  const { rows } = tree.buildFlattenedFlowRows({
    steps: [sw],
    collapsedIds: new Set(),
    expandedSubWfStepIds: new Set(),
    allWorkflows: [],
    currentWorkflowId: 'local',
  })
  const headers = rows.filter(r => r.kind === 'branch_header').map(r => r.label)
  assert.ok(headers.includes('多路分支 (Cases)'))
  assert.ok(headers.includes('默认兜底 (Default)'))

  const code = [
    '# [1] 状态分流  @af:sw1',
    "match ctx.switch_case('{{status}}', ['OK'], op='equals', save_to='sw_hit'):",
    '    case 1:',
    '        # [2] 分支一  @af:c1',
    "        ctx.log('ok')",
    '    case _:',
    '        # [3] 兜底  @af:d1',
    "        ctx.log('fallback')",
  ].join('\n')
  const ranges = tree.parseCodeStepRanges(code)
  assert.equal(ranges.get('sw1')?.startLine, 1)
  assert.equal(ranges.get('sw1')?.endLine, 8)
  assert.equal(ranges.get('c1')?.startLine, 4)
  assert.equal(ranges.get('d1')?.startLine, 7)

  const fixedWait = { ...step('fw', 'wait'), enabled: true, params: { ms: 500, smart_wait: false }, delay_before_ms: 0 }
  assert.equal(tree.stepLinks([fixedWait, sw], fixedWait, 0).length, 0)
  const merged = tree.optimizeWaitSteps([fixedWait, sw], 100, 'merge')
  assert.equal(merged.count, 0)
})
