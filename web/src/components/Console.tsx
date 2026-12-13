import { ask } from './DeskDialogs'
import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { toast } from 'sonner'
import { Plus, Clock, Ticket, X } from 'lucide-react'
import { request } from '../api'
import type { PublicAccount, AfkWorkerState, NavTab } from '../types'
import { PERMANENT_REDEEM_CODES } from '../constants'
import './console.css'

interface Code {
  code: string
  expiry: string | null
  auto: number
  total: number
  pending: number
}
interface Plan {
  id: number
  spec: { scope: string; groups: string[]; accountIds: string[]; hours: number; wait: boolean }
  enabled: number
  due: number
  result: string
}
interface Data {
  groups: string[]
  members: Record<string, string>
  plans: Plan[]
  codes: Code[]
  waiting: Record<string, number>
  busy: Record<string, string>
  today: string
}
const initial: Data = { groups: [], members: {}, plans: [], codes: [], waiting: {}, busy: {}, today: '' }
export function useWorkspace(accounts: PublicAccount[], navigate: (tab: NavTab) => void) {
  const [data, setData] = useState(initial)
  const [selected, setSelected] = useState<string[]>([])
  const [folders, setFolders] = useState<string[]>([])
  const [error, setError] = useState('')
  const reload = useCallback(async () => {
    try {
      setData(await request<Data>('/api/console'))
      setError('')
    } catch (e) {
      setError(String(e))
    }
  }, [])
  useEffect(() => {
    void reload()
    const t = setInterval(() => void reload(), 6000)
    return () => clearInterval(t)
  }, [reload])
  useEffect(() => {
    const ids = new Set(accounts.map((a) => a.id))
    setSelected((prev) => prev.filter((id) => ids.has(id)))
  }, [accounts])
  const post = async <T,>(path: string, body: unknown = {}) => {
    const result = await request<T>('/api/console/' + path, { method: 'POST', body: JSON.stringify(body) })
    await reload()
    return result
  }
  return { ...data, accounts, selected, setSelected, folders, setFolders, navigate, reload, post, error }
}
export const Workspace = createContext<ReturnType<typeof useWorkspace>>(null!)
export const useDesk = () => useContext(Workspace)
export function failure(e: unknown) {
  toast.error(e instanceof Error ? e.message : String(e))
}
export function GroupField({ value, change }: { value: string; change: (g: string) => void }) {
  const { groups, codes, today } = useDesk()
  return (
    <div className="desk line">
      <label>
        加入分组{' '}
        <select value={value} onChange={(e) => change(e.target.value)}>
          <option value="">未分组</option>
          {groups.map((g) => (
            <option key={g}>{g}</option>
          ))}
        </select>
      </label>
      <small>
        云端新建成功后自动领取 {codes.filter((c) => c.auto && (!c.expiry || c.expiry >= today)).length}{' '}
        个已启用的码，过期跳过
      </small>
    </div>
  )
}
export function Groups({ value, change }: { value: string[]; change: (v: string[]) => void }) {
  const { groups, members, accounts } = useDesk()
  return (
    <div className="line groups">
      {groups.map((g) => (
        <label key={g}>
          <input
            type="checkbox"
            checked={value.includes(g)}
            onChange={(e) => change(e.target.checked ? [...value, g] : value.filter((x) => x !== g))}
          />
          {g} <small>{accounts.filter((a) => members[a.id] === g).length}</small>
        </label>
      ))}
      {groups.length > 0 && (
        <button
          type="button"
          className="plain"
          onClick={() => change(value.length === groups.length ? [] : groups)}
        >
          {value.length === groups.length ? '清除分组' : '全选分组'}
        </button>
      )}
    </div>
  )
}
export function Selection() {
  const { accounts, selected, setSelected, members, navigate, groups } = useDesk()
  const ids = new Set(selected)
  const complete = groups.filter((g) => {
    const list = accounts.filter((a) => members[a.id] === g)
    return list.length && list.every((a) => ids.has(a.id))
  })
  return (
    <section className="desk surface">
      <div className="line">
        <b>
          已选 {selected.length} / {accounts.length} 个账号
        </b>
        <span className="grow" />
        <button onClick={() => navigate('accounts')}>逐个选择</button>
        <button onClick={() => setSelected(accounts.map((a) => a.id))}>全选账号</button>
        <button onClick={() => setSelected([])}>清空</button>
      </div>
      <Groups
        value={complete}
        change={(v) =>
          setSelected(
            accounts
              .filter(
                (a) => v.includes(members[a.id]) || (!complete.includes(members[a.id]) && ids.has(a.id)),
              )
              .map((a) => a.id),
          )
        }
      />
      <small>
        {accounts
          .filter((a) => ids.has(a.id))
          .slice(0, 5)
          .map((a) => a.alias)
          .join('、')}
        {selected.length > 5 ? ' 等' : ''} · 挂机中的账号会等待空闲
      </small>
    </section>
  )
}
export function TimeLimit({
  minutes,
  finish,
  onChange,
}: {
  minutes: number
  finish: boolean
  onChange: (m: number, f: boolean) => void
}) {
  return (
    <div className="desk line px-5 py-3">
      <label>
        时长{' '}
        <input
          type="number"
          style={{ width: 90 }}
          value={minutes || ''}
          min={0}
          max={525600}
          placeholder="不限"
          onChange={(e) => onChange(Math.max(0, Math.floor(+e.target.value)), finish)}
        />{' '}
        分钟
      </label>
      {minutes > 0 ? (
        <select
          value={finish ? 'end' : 'now'}
          onChange={(e) => onChange(minutes, e.target.value === 'end')}
        >
          <option value="end">打完当前对局再停</option>
          <option value="now">到时立即请求停止</option>
        </select>
      ) : (
        <small>留空或 0 表示不限时长</small>
      )}
    </div>
  )
}
export function remaining(w: AfkWorkerState) {
  if (!w.deadline || w.status !== 'running') return ''
  const left = Math.ceil(w.deadline - Date.now() / 1000)
  return left > 0
    ? ' · 剩余 ' + Math.floor(left / 60) + '分' + (left % 60) + '秒'
    : w.finishMatch
      ? ' · 本局后停止'
      : ' · 停止中'
}
export function Plans({ workers }: { workers: AfkWorkerState[] }) {
  const { plans, post, selected, folders, accounts, members, waiting } = useDesk()
  const [open, setOpen] = useState(false)
  const [scope, setScope] = useState(selected.length ? 'fixed' : 'groups')
  const [chosen, setChosen] = useState(folders)
  const [hours, setHours] = useState(4)
  const [immediate, setImmediate] = useState(false)
  const [wait, setWait] = useState(true)
  const [sending, setSending] = useState(false)
  const count =
    scope === 'fixed'
      ? selected.length
      : scope === 'all'
        ? accounts.length
        : accounts.filter((a) => chosen.includes(members[a.id])).length
  const timed = workers.filter((w) => w.deadline && w.status === 'running')
  return (
    <div className="desk stack">
      <div className="line">
        <h1>定时任务</h1>
        <span className="grow" />
        <button className="primary" onClick={() => setOpen(true)}>
          <Plus />
          新建定时领取
        </button>
      </div>
      <p>关闭网页后服务继续执行。后端重启时每个计划最多补跑一次，日常收菜不领取国家等级奖励。</p>
      {open && (
        <form
          className="surface stack"
          onSubmit={async (e) => {
            e.preventDefault()
            setSending(true)
            try {
              await post('plans', {
                scope,
                groups: chosen,
                accountIds: scope === 'fixed' ? selected : [],
                hours,
                immediate,
                wait,
              })
              setOpen(false)
              toast.success('计划已保存')
            } catch (e) {
              failure(e)
            } finally {
              setSending(false)
            }
          }}
        >
          <div className="line">
            <b>日常收菜</b>
            <span className="grow" />
            <button type="button" onClick={() => setOpen(false)}>
              <X />
            </button>
          </div>
          <div className="line">
            <select value={scope} onChange={(e) => setScope(e.target.value)}>
              <option value="fixed">已选账号（固定名单）</option>
              <option value="groups">动态分组（可多选）</option>
              <option value="all">全部账号（含以后新增）</option>
            </select>
            <label>
              每{' '}
              <input
                style={{ width: 80 }}
                type="number"
                required
                min="1"
                max="8760"
                value={hours}
                onChange={(e) => setHours(+e.target.value)}
              />{' '}
              小时
            </label>
            <label>
              <input type="checkbox" checked={immediate} onChange={(e) => setImmediate(e.target.checked)} />
              立即执行首次
            </label>
            <select value={wait ? 'wait' : 'skip'} onChange={(e) => setWait(e.target.value === 'wait')}>
              <option value="wait">挂机后补领</option>
              <option value="skip">挂机时跳过</option>
            </select>
          </div>
          {scope === 'groups' && <Groups value={chosen} change={setChosen} />}
          {scope === 'fixed' && <Selection />}
          <button
            disabled={sending || (!count && !(scope === 'groups' && chosen.length))}
            className="primary"
          >
            保存计划 · 当前 {count} 个账号
          </button>
        </form>
      )}
      <section className="surface">
        <h2>领取计划 · {plans.length}</h2>
        {plans.map((p) => (
          <div className="line item" key={p.id}>
            <Clock />
            <div className="grow">
              <b>
                每 {p.spec.hours} 小时 ·{' '}
                {p.spec.scope === 'fixed'
                  ? p.spec.accountIds.length + ' 个固定账号'
                  : p.spec.scope === 'all'
                    ? '全部账号'
                    : p.spec.groups.join('、')}
              </b>
              <p>
                {p.enabled ? '下次 ' + new Date(p.due * 1000).toLocaleString() : '已暂停'} ·{' '}
                {p.spec.wait ? '挂机后补领' : '挂机时跳过'} · {p.result || '尚未执行'}
              </p>
            </div>
            <button
              onClick={() => post('plans/' + p.id + '/' + (p.enabled ? 'pause' : 'resume')).catch(failure)}
            >
              {p.enabled ? '暂停' : '恢复'}
            </button>
            <button
              onClick={async () =>
                (await ask('删除定时计划', '已入队的任务会继续执行。', '确认删除')) &&
                post('plans/' + p.id + '/delete').catch(failure)
              }
            >
              删除
            </button>
          </div>
        ))}
        <p>待处理或执行中 {Object.keys(waiting).length} 个账号，结果见任务中心。</p>
      </section>
      <section className="surface">
        <h2>限时挂机 · {timed.length}</h2>
        <p>在启动挂机时设置。后端关闭后不会自动重新匹配。</p>
        {timed.map((w) => (
          <div className="item" key={w.accountId}>
            {w.alias}
            {remaining(w)} · {w.finishMatch ? '本局后停' : '到时停止'}
          </div>
        ))}
      </section>
    </div>
  )
}
export function Codes() {
  const { codes, selected, post, today } = useDesk()
  const [draft, setDraft] = useState<Code | null>(null)
  const [instant, setInstant] = useState(false)
  const [sending, setSending] = useState(false)
  const send = async (list: string[], save = false) => {
    setSending(true)
    try {
      const r = await post<{ queued: number; saved: number }>('codes', {
        codes: list,
        save,
        edit: save && draft?.total !== -1,
        auto: !!draft?.auto,
        expiry: draft?.expiry || null,
        accountIds: !save || instant ? selected : [],
      })
      toast.success(
        (save ? '保存 ' + r.saved + ' 个码 · ' : '') +
          '新增 ' +
          r.queued +
          ' 次兑换任务，已领或已排队的会跳过',
      )
      setDraft(null)
    } catch (e) {
      failure(e)
    } finally {
      setSending(false)
    }
  }
  return (
    <div className="desk stack">
      <div className="line">
        <h1>兑换码</h1>
        <span className="grow" />
        <button
          disabled={sending || !selected.length || !!draft}
          onClick={() => send([...PERMANENT_REDEEM_CODES])}
        >
          兑换内置 4 码
        </button>
        <button
          className="primary"
          onClick={() => {
            setInstant(false)
            setDraft({ code: '', total: -1, pending: 0, auto: 0, expiry: null })
          }}
        >
          <Plus />
          添加兑换码
        </button>
      </div>
      <Selection />
      {draft && (
        <form
          className="surface stack"
          onSubmit={(e) => {
            e.preventDefault()
            void send(
              draft.code
                .split(/\r?\n/)
                .map((c) => c.trim())
                .filter(Boolean),
              true,
            )
          }}
        >
          <b>{draft.total === -1 ? '每行一个兑换码 · 已存在的码保留原设置' : '修改兑换规则'}</b>
          <textarea
            required
            readOnly={draft.total !== -1}
            rows={3}
            value={draft.code}
            onChange={(e) => setDraft({ ...draft, code: e.target.value })}
          />
          <div className="line">
            <label>
              有效至{' '}
              <input
                type="date"
                min={today}
                value={draft.expiry || ''}
                onChange={(e) => setDraft({ ...draft, expiry: e.target.value || null })}
              />
            </label>
            <button type="button" onClick={() => setDraft({ ...draft, expiry: null })}>
              永久
            </button>
            <small>{draft.expiry ? '含截止日当天，按服务端本地时间' : '永久有效'}</small>
          </div>
          <label>
            <input
              type="checkbox"
              checked={!!draft.auto}
              onChange={(e) => setDraft({ ...draft, auto: +e.target.checked })}
            />
            以后云端新建的账号自动领取（含批量新建）
          </label>
          <label>
            <input
              type="checkbox"
              disabled={!selected.length}
              checked={instant}
              onChange={(e) => setInstant(e.target.checked)}
            />
            同时给已选 {selected.length} 个账号兑换
          </label>
          <div className="line">
            <button className="primary" disabled={sending}>
              保存规则
            </button>
            <button type="button" onClick={() => setDraft(null)}>
              取消
            </button>
          </div>
        </form>
      )}
      <section className="surface">
        <h2>兑换码库 · {codes.length}</h2>
        {codes.map((c) => (
          <div key={c.code} className="line item">
            <Ticket />
            <div className="grow">
              <b>{c.code}</b>
              <p>
                {c.expiry ? (c.expiry < today ? '已过期 ' : '有效至 ') + c.expiry : '永久'} · 已领 {c.total}{' '}
                · 排队 {c.pending}
              </p>
            </div>
            <span>{c.auto ? '新号自动领' : '手动'}</span>
            <button
              onClick={() => {
                setInstant(false)
                setDraft(c)
                window.scrollTo(0, 0)
              }}
            >
              设置
            </button>
            <button
              disabled={!!draft || !selected.length || sending || !!(c.expiry && c.expiry < today)}
              onClick={() => send([c.code])}
            >
              兑换给已选
            </button>
          </div>
        ))}
      </section>
    </div>
  )
}
