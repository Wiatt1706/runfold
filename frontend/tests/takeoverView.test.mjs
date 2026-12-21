import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'vite'

const server = await createServer({ configFile:false, optimizeDeps:{noDiscovery:true}, server:{middlewareMode:true,hmr:false} })
const { takeoverView } = await server.ssrLoadModule('/src/components/Mobile/takeoverView.ts')
await server.close()

const screen = {width:1920, height:1080, monitor:0}
const view = {width:360, height:202.5, viewWidth:360, viewHeight:270}
const region = {capture_mode:'region', offset_x:240, offset_y:90, orig_width:480, orig_height:360}

test('physical region stays centered at the same coordinates across video resolutions', () => {
  const target = takeoverView(region,screen,view)
  assert.deepEqual(target,{center:{x:.25,y:.25},aspect:4/3,zoom:4})
  const window = takeoverView({...region,capture_mode:'window'},screen,{...view,width:359,height:202})
  assert.deepEqual(window.center,target.center)
  assert.ok(window.zoom >= 4 && window.zoom < 4.02)
})

test('do not translate browser, other monitor or stale rectangles into desktop input', () => {
  for (const diff of [{capture_mode:'none'}, {capture_mode:'web_selector'}, {is_web_viewport:true},
    {offset_x:-1}, {offset_y:730}, {orig_width:0}, {orig_height:NaN}]) {
    assert.equal(takeoverView({...region,...diff},screen,view),undefined)
  }
  assert.equal(takeoverView(region,{...screen,monitor:1},view),undefined)
  assert.equal(takeoverView(region,{...screen,width:0},view),undefined)
  assert.equal(takeoverView(undefined,screen,view),undefined)
})

test('bounded zoom for tiny targets and safe default before video layout', () => {
  assert.equal(takeoverView({...region,orig_width:20,orig_height:10},screen,view).zoom,16)
  assert.equal(takeoverView(region,screen,{...view,width:0,height:0}).zoom,1)
})
