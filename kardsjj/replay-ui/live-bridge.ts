import { execFile } from 'node:child_process'
import { existsSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import type { ServerResponse } from 'node:http'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'
import { promisify } from 'node:util'
import type { Connect } from 'vite'

const execFileAsync = promisify(execFile)
const GAME_DIR = process.env.KARDS_PRIVATE_GAME_DIR || ''
const ACTIONS_PATH = join(GAME_DIR, 'kards-allmatchactions.jsonl')
const ACTORS_PATH = join(GAME_DIR, 'kards-card-actors.txt')
const SNAPSHOT_PATH = join(GAME_DIR, 'kards-cards-snapshot.jsonl')
const STATE_PACKAGE_PATH = join(GAME_DIR, 'kards-state-package.json')
const REQUEST_PATH = join(GAME_DIR, 'kards-probe-request.txt')

interface PrivateProcess {
  pid: number
  path: string
  startedAt: string
}

interface FileSummary {
  exists: boolean
  bytes: number
  lines: number
  updatedAt: string | null
}

interface ProbeStatePackage {
  format: string
  probe_version: string
  probe_session: string
  export_sequence: number
  request_id?: string
  process_started_at?: string
  match_identity?: string
  match_ambiguous: boolean
  selected_match?: { address: string; full_name: string; object_index: number; action_count: number }
  match_candidates: Array<{ address: string; full_name: string; object_index: number; action_count: number }>
  action_watermark: { count: number; last_action_id?: number; last_action_type?: string }
  visual_cards: unknown[]
  logic_cards: unknown[]
  base_logic_cards?: unknown[]
  base_logic_card_count?: number
  current_match_cards?: unknown[]
  current_match_card_count?: number
  current_match_batch?: {
    selection_rule: string
    valid_batch_count: number
    visual_overlap?: number
    non_deck_count?: number
    selection_ambiguous: boolean
    captured_at_action_count: number
    is_start_anchor: boolean
  }
  runtime_override_diagnostics?: Array<{
    card_id: number
    runtime_class: string
    base_location: number
    runtime_location: number
    safe_to_auto_merge: boolean
  }>
  field_coverage: {
    total_logic_cards: number
    total_visual_cards: number
    with_attack: number
    with_defense: number
    with_location: number
    with_side: number
    with_location_number: number
    visual_with_references: number
  }
}

interface ObservationState {
  pid: number
  matchKey: string
  actionLines: number
  highWaterActionLines: number
  updatedAt: string | null
  regressionFrom: number | null
}

let observationState: ObservationState | null = null

function summarizeFile(path: string): FileSummary {
  if (!existsSync(path)) return { exists: false, bytes: 0, lines: 0, updatedAt: null }
  const stat = statSync(path)
  const text = stat.size > 0 ? readFileSync(path, 'utf8') : ''
  return {
    exists: true,
    bytes: stat.size,
    lines: text ? text.split(/\r?\n/).filter(Boolean).length : 0,
    updatedAt: stat.mtime.toISOString(),
  }
}

function readStatePackage(): ProbeStatePackage | null {
  if (!existsSync(STATE_PACKAGE_PATH)) return null
  try {
    const value = JSON.parse(readFileSync(STATE_PACKAGE_PATH, 'utf8')) as ProbeStatePackage
    if (value.format !== 'kards-private-state-package/v1') return null
    return value
  } catch {
    return null
  }
}

function summarizeStatePackage(value: ProbeStatePackage | null) {
  if (!value) return null
  return {
    probeVersion: value.probe_version,
    probeSession: value.probe_session,
    exportSequence: value.export_sequence,
    requestId: value.request_id ?? null,
    processStartedAt: value.process_started_at ?? null,
    matchIdentity: value.match_identity ?? null,
    matchAmbiguous: value.match_ambiguous,
    matchCandidates: value.match_candidates?.length ?? 0,
    selectedMatch: value.selected_match ?? null,
    actionWatermark: value.action_watermark,
    visualCards: value.visual_cards?.length ?? 0,
    logicCards: value.logic_cards?.length ?? 0,
    baseLogicCards: value.base_logic_card_count ?? value.base_logic_cards?.length ?? 0,
    currentMatchCards: value.current_match_card_count ?? value.current_match_cards?.length ?? 0,
    currentMatchBatch: value.current_match_batch ?? null,
    runtimeOverrideDiagnostics: value.runtime_override_diagnostics?.length ?? 0,
    fieldCoverage: value.field_coverage,
  }
}

function readActorCount(): number {
  if (!existsSync(ACTORS_PATH)) return 0
  const firstLine = readFileSync(ACTORS_PATH, 'utf8').split(/\r?\n/, 1)[0] || ''
  const match = firstLine.match(/(?:共|total)\s*(\d+)/i)
  return match ? Number(match[1]) : 0
}

function readActorRecordCount(): number {
  if (!existsSync(ACTORS_PATH)) return 0
  return readFileSync(ACTORS_PATH, 'utf8').split(/\r?\n/).filter((line) => line.startsWith('cls=')).length
}

function readLastAction(): { idx: number; actionType: string } | null {
  if (!existsSync(ACTIONS_PATH)) return null
  const lines = readFileSync(ACTIONS_PATH, 'utf8').split(/\r?\n/).filter(Boolean)
  if (!lines.length) return null
  try {
    const value = JSON.parse(lines.at(-1)!) as Record<string, unknown>
    return {
      idx: typeof value.idx === 'number' ? value.idx : lines.length,
      actionType: typeof value.action_type === 'string' ? value.action_type : 'UNKNOWN',
    }
  } catch {
    return { idx: lines.length, actionType: 'INVALID_JSON' }
  }
}

function readAllActions(): unknown[] {
  if (!existsSync(ACTIONS_PATH)) return []
  return readFileSync(ACTIONS_PATH, 'utf8')
    .split(/\r?\n/)
    .filter(Boolean)
    .map((line) => { try { return JSON.parse(line) as unknown } catch { return null } })
    .filter((value): value is unknown => value !== null)
}

async function findPrivateProcess(): Promise<PrivateProcess | null> {
  const command = [
    "$items = @(Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'kards-Win64-Shipping.exe' -and $_.ExecutablePath -like '*KLink-standalone-game*' })",
    "if ($items.Count -eq 0) { exit 0 }",
    "$item = $items[0]",
    "$process = Get-Process -Id $item.ProcessId",
    "[pscustomobject]@{ pid = $item.ProcessId; path = $item.ExecutablePath; startedAt = $process.StartTime.ToUniversalTime().ToString('o') } | ConvertTo-Json -Compress",
  ].join('; ')
  const { stdout } = await execFileAsync('powershell.exe', ['-NoProfile', '-Command', command], { windowsHide: true })
  if (!stdout.trim()) return null
  const process = JSON.parse(stdout.trim()) as PrivateProcess
  return { pid: Number(process.pid), path: process.path, startedAt: process.startedAt }
}

export async function getPrivateLiveStatus() {
  const process = await findPrivateProcess()
  const actions = summarizeFile(ACTIONS_PATH)
  const actors = summarizeFile(ACTORS_PATH)
  const snapshot = summarizeFile(SNAPSHOT_PATH)
  const lastAction = readLastAction()
  const actorCount = readActorCount()
  const actorRecords = readActorRecordCount()
  const statePackageFile = summarizeFile(STATE_PACKAGE_PATH)
  const statePackage = readStatePackage()
  const packageSummary = summarizeStatePackage(statePackage)
  const matchKey = statePackage?.probe_session && statePackage.match_identity
    ? `${statePackage.probe_session}:${statePackage.match_identity}`
    : `pid:${process?.pid ?? 'none'}`
  if (!process) {
    observationState = null
  } else if (!observationState || observationState.pid !== process.pid || observationState.matchKey !== matchKey) {
    observationState = {
      pid: process.pid,
      matchKey,
      actionLines: actions.lines,
      highWaterActionLines: actions.lines,
      updatedAt: actions.updatedAt,
      regressionFrom: null,
    }
  } else {
    const exportChanged = actions.updatedAt !== observationState.updatedAt
    if (exportChanged && actions.lines < observationState.actionLines) {
      observationState.regressionFrom = Math.max(observationState.highWaterActionLines, observationState.actionLines)
    } else if (actions.lines >= observationState.highWaterActionLines) {
      observationState.regressionFrom = null
    }
    observationState.actionLines = actions.lines
    observationState.highWaterActionLines = Math.max(observationState.highWaterActionLines, actions.lines)
    observationState.updatedAt = actions.updatedAt
  }

  if (!process) {
    return {
      phase: 'not_running',
      connected: false,
      message: '没有检测到 KLink 私服测试客户端。',
      issue: null,
      process: null,
      export: { actions, actors, snapshot, statePackage: statePackageFile, actorCount, actorRecords, lastAction, packageSummary },
    }
  }

  const processStart = Date.parse(process.startedAt)
  const newestExport = Math.max(Date.parse(actions.updatedAt || '1970-01-01'), Date.parse(actors.updatedAt || '1970-01-01'), Date.parse(statePackageFile.updatedAt || '1970-01-01'))
  if (newestExport < processStart) {
    return {
      phase: 'connected_no_export',
      connected: true,
      message: '已连接私服客户端，等待本次启动的状态导出。',
      issue: '当前文件来自旧进程，已禁止作为本局状态使用。',
      process,
      export: { actions, actors, snapshot, statePackage: statePackageFile, actorCount, actorRecords, lastAction, packageSummary },
    }
  }

  const packageMatchesProcess = Boolean(statePackage?.process_started_at && statePackage.process_started_at === process.startedAt)
  if (statePackage && packageMatchesProcess && !statePackage.selected_match) {
    return {
      phase: 'waiting_for_match',
      connected: true,
      message: `v36 状态包序号 ${statePackage.export_sequence} 已收到；当前没有活动对局。`,
      issue: '进入私服对局后点击“同步一次”，届时验证 match identity 与动作水位。',
      process,
      export: { actions, actors, snapshot, statePackage: statePackageFile, actorCount, actorRecords, lastAction, packageSummary },
    }
  }

  if (statePackage && packageMatchesProcess && statePackage.match_ambiguous) {
    return {
      phase: 'match_ambiguous',
      connected: true,
      message: `发现 ${statePackage.match_candidates.length} 个对局候选，无法唯一选择。`,
      issue: '已停止驱动战场；需要用对局身份或世界/控制器归属排除旧 BP_OnlineMatch_C。',
      process,
      export: { actions, actors, snapshot, statePackage: statePackageFile, actorCount, actorRecords, lastAction, packageSummary },
    }
  }

  const currentObservation = observationState
  if (currentObservation?.regressionFrom !== null && currentObservation?.regressionFrom !== undefined) {
    return {
      phase: 'action_regression',
      connected: true,
      message: `动作导出从 ${currentObservation.regressionFrom} 条回退到 ${actions.lines} 条。`,
      issue: '无法确认这是新对局，还是探针选中了另一个 BP_OnlineMatch_C 实例；已停止驱动战场。',
      process,
      export: { actions, actors, snapshot, statePackage: statePackageFile, actorCount, actorRecords, lastAction, packageSummary },
    }
  }

  if (statePackage && packageMatchesProcess && statePackage.selected_match) {
    const coverage = statePackage.field_coverage
    const baseLogicCards = statePackage.base_logic_card_count ?? statePackage.base_logic_cards?.length ?? 0
    const currentMatchCards = statePackage.current_match_card_count ?? statePackage.current_match_cards?.length ?? 0
    const batch = statePackage.current_match_batch
    const runtimeOverrideCount = statePackage.runtime_override_diagnostics?.length ?? 0
    return {
      phase: 'state_package_partial',
      connected: true,
      message: `状态包 #${statePackage.export_sequence}：${statePackage.action_watermark.count} 条动作、筛出 ${currentMatchCards} 个本局候选（基础逻辑卡 ${baseLogicCards} / 全部候选 ${coverage.total_logic_cards}）。`,
      issue: runtimeOverrideCount > 0
        ? `检测到 ${runtimeOverrideCount} 个“初始化副本与运行时实例”位置冲突；已保留诊断且禁止自动合并，暂不驱动战场。`
        : !batch || batch.valid_batch_count === 0
          ? '开局 82 对象批次已失效或被回收；运行时对象仍保留在全量证据中，暂不驱动战场。'
        : batch.selection_ambiguous
        ? `结构筛选仍有 ${batch.valid_batch_count} 个完整批次；当前按屏幕可见 CardID 重合度选取，尚需继续跨动作验证，暂不驱动战场。`
        : '本局对象批次已唯一；仍需补齐 HQ 之外的资源、效果及视觉对象→逻辑对象关联，暂不驱动战场。',
      process,
      export: { actions, actors, snapshot, statePackage: statePackageFile, actorCount, actorRecords, lastAction, packageSummary },
    }
  }

  const snapshotFresh = Boolean(snapshot.updatedAt && Date.parse(snapshot.updatedAt) >= processStart)
  return {
    phase: 'data_detected_snapshot_missing',
    connected: true,
    message: `已收到 ${actions.lines} 条动作；探针检测到 ${actorCount} 个对象，实际导出 ${actorRecords} 条。`,
    issue: snapshotFresh
      ? '当前卡牌快照尚未证明满足完整第 0 帧合同，暂不驱动战场。'
      : '完整第 0 帧快照缺失或属于旧进程，暂不驱动战场。',
    process,
    export: { actions, actors, snapshot, statePackage: statePackageFile, actorCount, actorRecords, lastAction, packageSummary },
  }
}

export async function requestPrivateExport() {
  const process = await findPrivateProcess()
  if (!process) throw new Error('私服测试客户端未运行。')
  const requestId = randomUUID()
  writeFileSync(REQUEST_PATH, `request_id=${requestId}\nprocess_started_at=${process.startedAt}\n`, 'utf8')
  const deadline = Date.now() + 12000
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 250))
    const statePackage = readStatePackage()
    if (statePackage?.request_id === requestId && statePackage.process_started_at === process.startedAt) {
      return { ok: true, requestedAt: new Date().toISOString(), requestId, status: await getPrivateLiveStatus() }
    }
  }
  throw new Error('已发送同步请求，但 12 秒内没有收到匹配本次 requestId 的原子状态包。')
}

function sendJson(response: ServerResponse, status: number, value: unknown) {
  response.statusCode = status
  response.setHeader('Content-Type', 'application/json; charset=utf-8')
  response.setHeader('Cache-Control', 'no-store')
  response.end(JSON.stringify(value))
}

export function privateLiveMiddleware(): Connect.NextHandleFunction {
  return async (request, response, next) => {
    if (!GAME_DIR) return next()
    const url = request.url?.split('?', 1)[0]
    if (url === '/api/private-live/status' && request.method === 'GET') {
      try {
        sendJson(response, 200, await getPrivateLiveStatus())
      } catch (error) {
        sendJson(response, 500, { phase: 'error', connected: false, message: '读取私服状态失败。', issue: error instanceof Error ? error.message : String(error) })
      }
      return
    }
    if (url === '/api/private-live/refresh' && request.method === 'POST') {
      try {
        sendJson(response, 200, await requestPrivateExport())
      } catch (error) {
        sendJson(response, 409, { ok: false, message: error instanceof Error ? error.message : String(error) })
      }
      return
    }
    if (url === '/api/private-live/snapshot' && request.method === 'GET') {
      try {
        sendJson(response, 200, { statePackage: readStatePackage(), actions: readAllActions() })
      } catch (error) {
        sendJson(response, 500, { error: error instanceof Error ? error.message : String(error) })
      }
      return
    }
    next()
  }
}
