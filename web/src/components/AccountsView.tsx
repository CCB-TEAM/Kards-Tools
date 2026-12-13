import { ask } from './DeskDialogs'
import { GroupDialog } from './GroupDialog'
import { useState, useEffect } from 'react'
import { Shield, Anchor, Plane, Star, ChevronRight, Columns3, RefreshCw, Plus, X } from 'lucide-react'
import { toast } from 'sonner'
import type { AfkWorkerState, BatchCreateItem, PublicAccount, OperationTask } from '../types'
import { useTheme } from '../theme/ThemeContext'
import { api, request } from '../api'
import { Groups, failure, remaining, useDesk } from './Console'

interface AccountsViewProps {
  task: (t: OperationTask) => void
  start: () => void
  reload: () => Promise<void>
  accounts: PublicAccount[]
  hasCurrentRegistry: boolean
  refreshingAll: boolean
  busyAccountMap: Record<string, string>
  batchItems: BatchCreateItem[]
  afkWorkers: AfkWorkerState[]
  onOpenAdd: () => void
  onOpenBatchCreate: () => void
  onClearBatchItems: () => void
  onImportCurrent: () => void
  onRefreshAll: () => void
  onSwitch: (account: PublicAccount, restartGame: boolean) => void
  onToggleAfk: (account: PublicAccount, isRunning: boolean) => void
  onRefresh: (account: PublicAccount) => void
  onLinkEmail: (account: PublicAccount) => void
  onEdit: (account: PublicAccount) => void
  onDelete: (account: PublicAccount) => void
}

export function AccountsView(p: AccountsViewProps) {
  const { theme } = useTheme()
  const { accounts, batchItems, onClearBatchItems } = p
  const { members, selected, setSelected, folders, setFolders, navigate, post, waiting, busy } = useDesk()
  const [query, search] = useState(''),
    [tag, setTag] = useState(''),
    [status, filter] = useState('全部'),
    [mail, setMail] = useState('全部邮箱'),
    [sort, order] = useState('最新创建')
  const [page, setPage] = useState(0),
    [id, open] = useState(''),
    [claims, setClaims] = useState<string[]>([])
  const [columns, setColumns] = useState<string[]>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem('kt.columns') || 'null')
      if (Array.isArray(saved)) return saved
    } catch {}
    return ['分组', '状态', '国家等级', '金币', '钻石', '邮箱']
  })
  const [panel, show] = useState(''),
    [groupDialog, setGroupDialog] = useState<{ ids: string[]; create: boolean; hidden: number } | null>(
      null,
    ),
    [name, setName] = useState('')
  const [running, run] = useState(false)
  const workers = new Map(p.afkWorkers.map((w) => [w.accountId, w]))
  const ids = new Set(selected)
  const active = (key: string) => ['running', 'stopping'].includes(workers.get(key)?.status || '')
  const state = (key: string) =>
    waiting[key]
      ? '等待中'
      : active(key)
        ? '挂机中'
        : busy[key]
          ? '执行中'
          : workers.get(key)?.status === 'error'
            ? '异常'
            : '空闲'
  const list = accounts.filter(
    (a) =>
      (!folders.length || folders.includes(members[a.id] || '')) &&
      (!tag || a.tags.includes(tag)) &&
      (mail === '全部邮箱' || (mail === '已绑定') === !!a.profile?.email) &&
      [
        a.alias,
        a.profile?.playerName,
        a.profile?.playerId,
        a.profile?.email,
        a.profile?.linkerAccount,
        a.note,
        ...a.tags,
      ]
        .join(' ')
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  )
  const maxLevel = (a: PublicAccount) =>
    Math.max(0, ...(Object.values(a.profile?.nations || {}) as number[]))
  const result = list
    .filter((a) => status === '全部' || state(a.id) === status)
    .sort((a, b) =>
      sort === '金币最多'
        ? (b.profile?.gold || 0) - (a.profile?.gold || 0)
        : sort === '钻石最多'
          ? (b.profile?.diamonds || 0) - (a.profile?.diamonds || 0)
          : sort === '等级最低'
            ? maxLevel(a) - maxLevel(b)
            : sort === '别名'
              ? a.alias.localeCompare(b.alias, 'zh', { numeric: true })
              : b.createdAt.localeCompare(a.createdAt),
    )
  const total = Math.max(1, Math.ceil(result.length / 50)),
    current = Math.min(page, total - 1),
    shown = result.slice(current * 50, current * 50 + 50)
  const tags = Array.from(new Set(accounts.flatMap((a) => a.tags)))
  const a = accounts.find((a) => a.id === id)
  const countries = { britain: '英国', germany: '德国', japan: '日本', soviet: '苏联', usa: '美国' }
  const allCols = ['分组', '状态', '国家等级', '金币', '钻石', '粉尘', '卡包', '邮箱', '标签', '备注']
  const selectedHidden = ids.size - result.filter((r) => ids.has(r.id)).length
  useEffect(() => {
    setPage(0)
  }, [folders, tag, mail, sort, query, status])
  useEffect(() => {
    if (!id) return
    let live = true
    setClaims([])
    request<string[]>('/api/console/claims/' + id)
      .then((r) => {
        if (live) setClaims(r)
      })
      .catch(failure)
    function key(e: KeyboardEvent) {
      if (e.key === 'Escape') open('')
    }
    document.addEventListener('keydown', key)
    return () => {
      live = false
      document.removeEventListener('keydown', key)
    }
  }, [id])
  function select(rows: PublicAccount[], on: boolean) {
    const next = new Set(ids)
    rows.forEach((r) => (on ? next.add(r.id) : next.delete(r.id)))
    setSelected([...next])
  }
  async function submit(fn: () => Promise<unknown>) {
    run(true)
    try {
      await fn()
      show('')
      open('')
      await p.reload()
    } catch (e) {
      failure(e)
    } finally {
      run(false)
    }
  }
  function cell(r: PublicAccount, key: string) {
    const f = r.profile
    if (key === '状态')
      return (
        <span className={'flag ' + (active(r.id) ? 'live' : state(r.id) === '异常' ? 'bad' : '')}>
          {state(r.id)}
        </span>
      )
    if (key === '分组') return members[r.id] || '未分组'
    if (key === '国家等级') {
      const w = workers.get(r.id)
      const nation =
        active(r.id) && w?.faction
          ? w.faction
          : (Object.keys(countries).find(
              (n) => f?.nations[n as keyof typeof countries] === maxLevel(r),
            ) as keyof typeof countries)
      return f && nation ? (
        <span
          title={Object.entries(f.nations)
            .map(([n, l]) => countries[n as keyof typeof countries] + ' ' + l)
            .join(' · ')}
        >
          {countries[nation]} Lv.
          {w?.nationProgress && active(r.id) ? w.nationProgress.level : f.nations[nation]}
        </span>
      ) : (
        '—'
      )
    }
    if (key === '邮箱') return f?.email ? '已绑定' : f ? '未绑定' : '—'
    if (key === '备注') return r.note || '—'
    if (key === '标签') return r.tags.join(' · ') || '—'
    return (
      (
        { 金币: f?.gold, 钻石: f?.diamonds, 粉尘: f?.dust, 卡包: f?.unopenedPacksCount } as Record<
          string,
          number | null | undefined
        >
      )[key]?.toLocaleString() ?? '—'
    )
  }
  return (
    <div className="desk stack">
      <div className="line">
        <h1>账号管理</h1>
        <span className="grow" />
        {p.hasCurrentRegistry && <button onClick={p.onImportCurrent}>导入本机</button>}
        <button disabled={p.refreshingAll} onClick={p.onRefreshAll}>
          <RefreshCw />
          全部刷新
        </button>
        <button onClick={p.onOpenBatchCreate}>批量新建</button>
        <button className="primary" onClick={p.onOpenAdd}>
          <Plus />
          新建账号
        </button>
      </div>
      {/* Live Batch Create Progress Bars */}
      {batchItems.length > 0 && (
        <div className="rounded-xl border border-[var(--border-default)] bg-[var(--bg-surface)] overflow-hidden">
          <div className="px-4 py-3 border-b border-[var(--border-default)] flex items-center justify-between gap-2">
            <span className="text-sm font-semibold text-[var(--text-primary)]">
              批量新建进度 ({batchItems.filter((i) => i.status === 'done').length}/{batchItems.length})
            </span>
            {batchItems.some((i) => i.status === 'done' || i.status === 'error') && (
              <button
                type="button"
                onClick={onClearBatchItems}
                className="text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                清除已完成
              </button>
            )}
          </div>
          <div className="max-h-52 overflow-auto divide-y divide-[var(--border-default)]">
            {batchItems.map((item) => {
              const barColor =
                item.status === 'error'
                  ? 'bg-rose-500'
                  : item.status === 'done'
                    ? 'bg-emerald-500'
                    : 'bg-blue-600'
              return (
                <div key={item.id} className="px-4 py-3 space-y-1.5">
                  <div className="flex items-center justify-between gap-3 text-xs">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="font-semibold text-[var(--text-primary)]">{item.tempAlias}</span>
                      <span
                        className={`truncate ${
                          item.status === 'error' ? 'text-rose-600' : 'text-[var(--text-muted)]'
                        }`}
                      >
                        {item.stageText}
                      </span>
                    </div>
                    <span className="font-mono tabular-nums text-[var(--text-secondary)] shrink-0">
                      {item.percent}%
                    </span>
                  </div>
                  <div className="h-2 w-full rounded-full bg-[var(--bg-subtle)] overflow-hidden">
                    <div
                      className={`h-full rounded-full ${barColor}`}
                      style={{
                        width: `${item.percent}%`,
                        transition: 'width 250ms var(--ease-out)',
                      }}
                    />
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      )}

      <div className="line sections">
        {['全部', '空闲', '挂机中', '等待中', '执行中', '异常'].map((k) => (
          <button key={k} className={status === k ? 'chosen' : ''} onClick={() => filter(k)}>
            {k} <span>{k === '全部' ? list.length : list.filter((a) => state(a.id) === k).length}</span>
          </button>
        ))}
      </div>
      <div className="line">
        <input
          className="grow"
          type="search"
          placeholder="搜索别名、呼号、ID、邮箱、标签或备注"
          value={query}
          onChange={(e) => search(e.target.value)}
        />
        <select value={tag} onChange={(e) => setTag(e.target.value)}>
          <option value="">全部标签</option>
          {tags.map((t) => (
            <option key={t}>{t}</option>
          ))}
        </select>
        <select value={mail} onChange={(e) => setMail(e.target.value)}>
          {['全部邮箱', '已绑定', '未绑定'].map((t) => (
            <option key={t}>{t}</option>
          ))}
        </select>
        <select value={sort} onChange={(e) => order(e.target.value)}>
          {['最新创建', '别名', '金币最多', '钻石最多', '等级最低'].map((t) => (
            <option key={t}>{t}</option>
          ))}
        </select>
        <button onClick={() => show(panel === 'columns' ? '' : 'columns')}>
          <Columns3 />
          显示列
        </button>
      </div>
      {panel === 'columns' && (
        <div className="line surface">
          {allCols.map((c) => (
            <label key={c}>
              <input
                type="checkbox"
                checked={columns.includes(c)}
                onChange={(e) => {
                  const next = e.target.checked ? [...columns, c] : columns.filter((t) => t !== c)
                  setColumns(next)
                  localStorage.setItem('kt.columns', JSON.stringify(next))
                }}
              />
              {c}
            </label>
          ))}
        </div>
      )}
      <div className="line">
        <button onClick={() => setGroupDialog({ ids: [...ids], create: true, hidden: selectedHidden })}>
          <Plus />
          新建分组
        </button>
        <button
          className={ids.size ? 'primary' : ''}
          disabled={!ids.size}
          title={ids.size ? '移动所有已选账号' : '先勾选要移动的账号'}
          onClick={() => setGroupDialog({ ids: [...ids], create: false, hidden: selectedHidden })}
        >
          批量移动分组 {ids.size ? '(' + ids.size + ')' : ''}
        </button>
        {groupDialog && <GroupDialog {...groupDialog} close={() => setGroupDialog(null)} />}
        <div
          className={
            !theme.navCollapsed && ['left', 'right'].includes(theme.navPosition) ? 'md:hidden' : ''
          }
        >
          <Groups value={folders} change={setFolders} />
        </div>
        {folders.length > 0 && (
          <button className="plain" onClick={() => setFolders([])}>
            取消筛选 · {folders.length} 组
          </button>
        )}
      </div>
      <div className="surface tablebox" key={current}>
        <table>
          <thead>
            <tr>
              <th>
                <input
                  aria-label="全选本页"
                  type="checkbox"
                  checked={!!shown.length && shown.every((r) => ids.has(r.id))}
                  onChange={(e) => select(shown, e.target.checked)}
                />
              </th>
              <th>账号 / 游戏呼号</th>
              {columns.map((c) => (
                <th className={c === '状态' ? 'mobileState' : ''} key={c}>
                  {c}
                </th>
              ))}
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r, i) => (
              <tr
                key={r.id}
                className={ids.has(r.id) ? 'selected' : ''}
                onClick={() => {
                  open(r.id)
                  setName(r.profile?.playerName || '')
                  show('')
                }}
              >
                <td onClick={(e) => e.stopPropagation()}>
                  <input
                    aria-label={'选择 ' + r.alias}
                    type="checkbox"
                    checked={ids.has(r.id)}
                    onChange={(e) => select([r], e.target.checked)}
                  />
                </td>
                <td>
                  <div className="line">
                    <span className={'avatar tone' + (i % 4)}>
                      {[<Shield />, <Anchor />, <Plane />, <Star />][i % 4]}
                    </span>
                    <div>
                      <b>{r.alias}</b>
                      {r.isActive && <small> · 本机</small>}
                      <small className="block">
                        {r.profile ? r.profile.playerName + ' · ' + r.profile.playerId : r.deviceIdMasked}
                      </small>
                    </div>
                  </div>
                </td>
                {columns.map((c) => (
                  <td className={c === '状态' ? 'mobileState' : ''} key={c}>
                    {cell(r, c)}
                  </td>
                ))}
                <td>
                  <button className="plain">
                    详情 <ChevronRight />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!shown.length && (
          <div className="empty">
            {accounts.length ? '没有符合条件的账号' : '暂无账号，请新建或导入本机账号'}
          </div>
        )}
      </div>
      <div className="line dock">
        <b>
          {ids.size
            ? '已选 ' + ids.size + (selectedHidden ? '（筛选外 ' + selectedHidden + '）' : '')
            : '共 ' + result.length + ' 个'}
        </b>
        {ids.size > 0 && (
          <button className="plain" onClick={() => setSelected([])}>
            清空
          </button>
        )}
        <button className="plain" onClick={() => select(result, true)}>
          全选筛选结果
        </button>
        <span className="grow" />
        <button disabled={!current} onClick={() => setPage(current - 1)}>
          上一页
        </button>
        {current + 1} / {total}
        <button disabled={current >= total - 1} onClick={() => setPage(current + 1)}>
          下一页
        </button>
        {!!ids.size && (
          <div className="line w-full">
            <button onClick={() => navigate('scripts')}>脚本</button>
            <button onClick={() => navigate('codes')}>兑换码</button>
            <button onClick={() => navigate('plans')}>定时领取</button>
            <button
              onClick={() => submit(async () => p.task((await api.refreshAll([...ids])).task))}
              disabled={running}
            >
              刷新
            </button>
            <button
              onClick={() => setGroupDialog({ ids: [...ids], create: false, hidden: selectedHidden })}
            >
              移动分组
            </button>
            <button
              onClick={() =>
                submit(async () => {
                  await request('/api/afk/batch-stop', {
                    method: 'POST',
                    body: JSON.stringify({ accountIds: [...ids] }),
                  })
                })
              }
              disabled={running}
            >
              停止挂机
            </button>
            <button className="primary" onClick={p.start}>
              批量挂机
            </button>
          </div>
        )}
      </div>
      {a && (
        <div className="shade" onClick={() => open('')}>
          <section className="drawer stack" onClick={(e) => e.stopPropagation()}>
            <div className="line">
              <h1 className="grow">{a.alias}</h1>
              <button onClick={() => open('')}>
                <X />
              </button>
            </div>
            <p>
              {a.profile?.playerName} · {a.profile?.playerId || a.deviceIdMasked} ·{' '}
              {members[id] || '未分组'}
            </p>
            <div className="surface stack">
              <div>
                {cell(a, '状态')} {workers.get(id)?.phase} {workers.get(id) && remaining(workers.get(id)!)}{' '}
                {waiting[id] ? ' · 待处理 ' + waiting[id] + ' 项' : ''}
              </div>
              <div className="line">
                {Object.entries(countries).map(([k, v]) => (
                  <span key={k}>
                    {v} Lv.{a.profile?.nations[k as keyof typeof countries] ?? '—'}
                  </span>
                ))}
              </div>
              <p>
                金币 {cell(a, '金币')} · 钻石 {cell(a, '钻石')} · 粉尘 {cell(a, '粉尘')} · 卡包{' '}
                {cell(a, '卡包')}
              </p>
              <p>
                {a.profile?.email || '未绑定邮箱'} · {a.tags.join('、')}
              </p>
              <p>{a.note}</p>
            </div>
            <div className="line">
              <button onClick={() => setGroupDialog({ ids: [id], create: false, hidden: 0 })}>
                移动分组
              </button>
              <button onClick={() => p.onEdit(a)}>编辑别名与标签</button>
              <button disabled={active(id)} onClick={() => p.onLinkEmail(a)}>
                绑定 / 切换邮箱
              </button>
              <button disabled={active(id)} onClick={() => show(panel === 'rename' ? '' : 'rename')}>
                游戏改名
              </button>
            </div>
            {panel === 'rename' && (
              <form
                className="line"
                onSubmit={async (e) => {
                  e.preventDefault()
                  if (await ask('确认游戏改名', '确认修改游戏呼号为「' + name.trim() + '」？', '确认改名'))
                    void submit(async () => {
                      await post('rename/' + id, { name })
                      toast.success('游戏呼号已更新')
                    })
                }}
              >
                <input required value={name} onChange={(e) => setName(e.target.value)} />
                <button disabled={running || !name.trim()}>提交游戏改名</button>
              </form>
            )}
            <h2>快捷操作</h2>
            <div className="line">
              <button
                className="primary"
                disabled={active(id) || !!p.busyAccountMap[id]}
                onClick={() => p.onSwitch(a, true)}
              >
                换号并重启
              </button>
              <button disabled={active(id) || !!p.busyAccountMap[id]} onClick={() => p.onSwitch(a, false)}>
                仅换号
              </button>
              <button onClick={() => p.onToggleAfk(a, active(id))}>
                {active(id) ? '停止挂机' : '启动挂机'}
              </button>
              <button disabled={!!p.busyAccountMap[id]} onClick={() => p.onRefresh(a)}>
                {active(id) ? '刷新资源' : '刷新档案'}
              </button>
            </div>
            <h2>已兑换 · {claims.length}</h2>
            <p>{claims.join('、') || '暂无记录'}</p>
            <button className="danger" disabled={active(id)} onClick={() => p.onDelete(a)}>
              删除账号
            </button>
          </section>
        </div>
      )}
    </div>
  )
}
