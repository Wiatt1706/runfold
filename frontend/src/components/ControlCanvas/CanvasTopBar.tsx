import type { RefObject } from 'react'
import { ArrowDown, ArrowUp, Leaf, QrCode, Search, SlidersHorizontal, Sparkles, Zap } from 'lucide-react'
import { t } from '../../locale'
import type { CanvasGroup, CanvasPrefs } from '../../types'
import { SimpleSelect } from '../ui/select'

interface CanvasTopBarProps {
  hasDevices: boolean
  liveCount: number
  totalCount: number
  savingsPct: number
  totalBpsText: string
  bandwidthMode: CanvasPrefs['bandwidth_mode']
  onCycleBandwidth: () => void
  query: string
  onQueryChange: (q: string) => void
  searchInputRef: RefObject<HTMLInputElement>
  searchMatchesCount: number
  searchIdx: number
  onSearchIdxChange: (next: (i: number) => number) => void
  filterOpen: boolean
  onToggleFilterOpen: () => void
  filterKind: 'all' | 'desktop' | 'mobile'
  onFilterKindChange: (k: 'all' | 'desktop' | 'mobile') => void
  filterGroup: string
  onFilterGroupChange: (g: string) => void
  groups: CanvasGroup[]
  hasActiveFilter: boolean
  onClearFilter: () => void
  onOpenMobileModal: () => void
}

export function CanvasTopBar({
  hasDevices,
  liveCount,
  totalCount,
  savingsPct,
  totalBpsText,
  bandwidthMode,
  onCycleBandwidth,
  query,
  onQueryChange,
  searchInputRef,
  searchMatchesCount,
  searchIdx,
  onSearchIdxChange,
  filterOpen,
  onToggleFilterOpen,
  filterKind,
  onFilterKindChange,
  filterGroup,
  onFilterGroupChange,
  groups,
  hasActiveFilter,
  onClearFilter,
  onOpenMobileModal,
}: CanvasTopBarProps) {
  return (
    <div className="cc-top-bar" onPointerDown={(e) => e.stopPropagation()}>
      <div className="cc-top-section cc-top-left">
        {hasDevices ? (
          <>
            <div className="cc-fleet-pills" role="status">
              <span className="cc-metric-item" title={t('在线实时 / 全部设备', 'Live / Total')}>
                <span className="cc-dot-live" />
                <strong>{liveCount}</strong>
                <span className="cc-metric-muted">/ {totalCount}</span>
              </span>
            </div>

            <span className="cc-bar-sep" />

            <button
              type="button"
              className="cc-bar-icon-btn"
              data-testid="canvas-bandwidth-hud"
              aria-label={t('带宽调度模式', 'Bandwidth scheduling mode')}
              title={
                bandwidthMode === 'eco'
                  ? t(`极致省流模式 · 省流 ${savingsPct}%（点击切换）`, `Eco mode · -${savingsPct}%`)
                  : bandwidthMode === 'high'
                    ? t(`高清优先模式 · ${totalBpsText}（点击切换）`, 'High quality mode')
                    : t(`智能省流模式 · 省流 ${savingsPct}%（点击切换）`, `Auto mode · -${savingsPct}%`)
              }
              onClick={onCycleBandwidth}
            >
              {bandwidthMode === 'eco' ? (
                <Leaf size={14} className="text-emerald-600" />
              ) : bandwidthMode === 'high' ? (
                <Zap size={14} className="text-amber-500" />
              ) : (
                <Sparkles size={14} className="text-[#0071e3]" />
              )}
            </button>
          </>
        ) : (
          <span className="cc-bar-brand-hint">{t('多设备实时中控台', 'Multi-Device Control Canvas')}</span>
        )}
      </div>

      <div className="cc-top-center">
        {hasDevices && (
          <div className="cc-search-center-wrap">
            <Search size={13} className="text-slate-400 shrink-0" />
            <input
              ref={searchInputRef}
              aria-label={t('搜索画布设备', 'Search canvas devices')}
              placeholder={t('定位设备名称或识别码…', 'Locate device or ID…')}
              value={query}
              onChange={(e) => onQueryChange(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  e.preventDefault()
                  onQueryChange('')
                  e.currentTarget.blur()
                } else if ((e.key === 'ArrowDown' || e.key === 'Enter') && searchMatchesCount > 0) {
                  e.preventDefault()
                  onSearchIdxChange((i) => (i + 1) % searchMatchesCount)
                } else if (e.key === 'ArrowUp' && searchMatchesCount > 0) {
                  e.preventDefault()
                  onSearchIdxChange((i) => (i - 1 + searchMatchesCount) % searchMatchesCount)
                }
              }}
            />
            {query.trim() && (
              <div className="cc-search-nav">
                <span className="cc-search-count">
                  {searchMatchesCount > 0 ? `${(searchIdx % searchMatchesCount) + 1}/${searchMatchesCount}` : '0'}
                </span>
                {searchMatchesCount > 1 && (
                  <>
                    <button
                      type="button"
                      className="cc-search-step-btn"
                      aria-label={t('上一个匹配', 'Previous match')}
                      onClick={() => onSearchIdxChange((i) => (i - 1 + searchMatchesCount) % searchMatchesCount)}
                    >
                      <ArrowUp size={11} />
                    </button>
                    <button
                      type="button"
                      className="cc-search-step-btn"
                      aria-label={t('下一个匹配', 'Next match')}
                      onClick={() => onSearchIdxChange((i) => (i + 1) % searchMatchesCount)}
                    >
                      <ArrowDown size={11} />
                    </button>
                  </>
                )}
              </div>
            )}
            <div className="relative">
              <button
                type="button"
                className="cc-filter-icon-btn"
                aria-label={t('筛选设备', 'Filter devices')}
                aria-expanded={filterOpen}
                data-active={filterKind !== 'all' || Boolean(filterGroup)}
                onClick={onToggleFilterOpen}
                title={t('按类型与分组筛选', 'Filter by type & group')}
              >
                <SlidersHorizontal size={13} />
                {(filterKind !== 'all' || Boolean(filterGroup)) && <span className="cc-filter-dot" />}
              </button>

              {filterOpen && (
                <div className="cc-filter-popover" role="dialog" aria-label={t('筛选条件', 'Filter options')}>
                  <div className="cc-filter-row">
                    <span className="cc-filter-label">{t('设备类型', 'Device type')}</span>
                    <div className="cc-kind-flat flex" role="group" aria-label={t('设备类型筛选', 'Device type filter')}>
                      {(['all', 'desktop', 'mobile'] as const).map((k) => (
                        <button
                          key={k}
                          type="button"
                          aria-pressed={filterKind === k}
                          onClick={() => onFilterKindChange(k)}
                        >
                          {k === 'all' ? t('全部', 'All') : k === 'desktop' ? t('电脑', 'PC') : t('手机', 'Phone')}
                        </button>
                      ))}
                    </div>
                  </div>

                  {groups.length > 0 && (
                    <div className="cc-filter-row">
                      <span className="cc-filter-label">{t('所属分组', 'Group')}</span>
                      <SimpleSelect
                        ariaLabel={t('按分组筛选', 'Filter by group')}
                        value={filterGroup}
                        onValueChange={onFilterGroupChange}
                        className="h-8 w-full text-xs"
                        options={[
                          { value: '', label: t('全部分组', 'All groups') },
                          ...groups.map((g) => ({ value: g.id, label: g.name })),
                        ]}
                      />
                    </div>
                  )}

                  {hasActiveFilter && (
                    <div className="pt-1 border-t border-slate-100 flex justify-end">
                      <button type="button" className="cc-clear-filter-btn" onClick={onClearFilter}>
                        {t('清除筛选', 'Clear')}
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      <div className="cc-top-section cc-top-right">
        <button
          type="button"
          className="cc-bar-btn"
          onClick={onOpenMobileModal}
          title={t('查看本机识别码与入站授权设置', 'Host ID & inbound permissions')}
        >
          <QrCode size={14} />
          <span className="hidden sm:inline">{t('本机被控', 'Host ID')}</span>
        </button>
      </div>
    </div>
  )
}
