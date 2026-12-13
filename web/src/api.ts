import type {
  AfkDashboard,
  AfkWorkerState,
  AppSettings,
  BatchCreateStatus,
  CurrentOverview,
  CustomScriptMeta,
  MachineStatus,
  NationFaction,
  OperationTask,
  PublicAccount,
  PublicBackup
} from './types'

export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {})
    }
  })

  const text = await resp.text()
  let data: Record<string, unknown> = {}
  if (text) {
    try {
      data = JSON.parse(text) as Record<string, unknown>
    } catch {
      // ignore non-json
    }
  }

  if (!resp.ok) {
    const detail =
      (typeof data.detail === 'string' && data.detail) ||
      (typeof data.error === 'string' && data.error) ||
      `请求失败 (HTTP ${resp.status})`
    throw new Error(detail)
  }

  return data as T
}

export const api = {
  getStatus: () => request<MachineStatus>('/api/status'),
  getServerConfig: () => request<{ ok: boolean; config: Record<string, unknown> }>('/api/server-config'),

  // Current active account workspace
  getCurrentOverview: (refresh = false) =>
    request<CurrentOverview>(`/api/current/overview?refresh=${refresh ? 'true' : 'false'}`),
  claimCrate: () => request<{ dust?: number; items?: unknown[] }>('/api/current/claim-crate', { method: 'POST' }),
  claimNationReward: (faction: string, level: number) =>
    request<Record<string, unknown>>('/api/current/claim-nation-reward', {
      method: 'POST',
      body: JSON.stringify({ faction, level })
    }),
  finishMission: (missionId: number, counter = 0) =>
    request<{ rewards?: unknown[] }>('/api/current/missions/finish', {
      method: 'POST',
      body: JSON.stringify({ missionId, counter })
    }),
  claimStoreFree: (payload?: { offerId?: number; groupId?: number | null; group?: number | null }) =>
    request<{ claimed: number; receipts: unknown[] }>('/api/current/store/claim-free', {
      method: 'POST',
      body: JSON.stringify(payload ?? {})
    }),
  openPack: (packId: number) =>
    request<{ cards?: Array<{ card_name: string; is_gold_card: boolean; new_card: boolean; dust: number }>; total_dust?: number }>(
      '/api/current/packs/open',
      { method: 'POST', body: JSON.stringify({ packId }) }
    ),
  openAllPacks: () =>
    request<{ openedCount: number; totalDust: number; results: unknown[] }>('/api/current/packs/open-all', {
      method: 'POST'
    }),
  redeemCurrent: (code: string) =>
    request<{ status: string; items?: unknown[] }>('/api/current/redeem', {
      method: 'POST',
      body: JSON.stringify({ code })
    }),
  skipAllTutorialsCurrent: () =>
    request<{
      ok: boolean
      skippedFactions: string[]
      failedFactions: Array<{ faction: string; error: string }>
    }>('/api/current/tutorials/skip-all', { method: 'POST' }),
  claimLoginRewardCurrent: () =>
    request<{ day?: number; reset?: string; rewards?: unknown[] }>('/api/current/login-reward/claim', {
      method: 'POST'
    }),

  // Background tasks & history
  listTasks: () => request<{ active: boolean; tasks: OperationTask[] }>('/api/tasks'),
  clearTasks: () => request<{ cleared: boolean }>('/api/tasks', { method: 'DELETE' }),

  // Scripts & batch (async multi-threaded)
  runBuiltinClaimFreeStore: (accountIds?: string[]) =>
    request<{ taskId: string; task: OperationTask }>('/api/scripts/builtin/claim-free-store', {
      method: 'POST',
      body: JSON.stringify({ accountIds: accountIds ?? null })
    }),
  runBuiltinDailyRoutine: (accountIds?: string[]) =>
    request<{ taskId: string; task: OperationTask }>('/api/scripts/builtin/daily-routine', {
      method: 'POST',
      body: JSON.stringify({ accountIds: accountIds ?? null })
    }),
  runBuiltinRedeemBatch: (codes: string[], accountIds?: string[]) =>
    request<{ taskId: string; task: OperationTask }>('/api/scripts/builtin/redeem-batch', {
      method: 'POST',
      body: JSON.stringify({ codes, accountIds: accountIds ?? null })
    }),
  runBuiltinSkipTutorials: (accountIds?: string[]) =>
    request<{ taskId: string; task: OperationTask }>('/api/scripts/builtin/skip-tutorials', {
      method: 'POST',
      body: JSON.stringify({ accountIds: accountIds ?? null })
    }),
  listCustomScripts: () => request<{ scripts: CustomScriptMeta[] }>('/api/scripts/custom'),
  runCustomScript: (scriptName: string, target: 'current' | 'selected', accountIds?: string[]) =>
    request<{ taskId: string; task: OperationTask }>('/api/scripts/custom/run', {
      method: 'POST',
      body: JSON.stringify({ scriptName, target, accountIds: accountIds ?? null })
    }),

  // Multi-account & switch
  listAccounts: () => request<{ accounts: PublicAccount[] }>('/api/accounts'),
  importCurrent: (payload: { alias?: string; note?: string; tags?: string; verify?: boolean }) =>
    request<{ account: PublicAccount; updated: boolean; warning?: string }>(
      '/api/accounts/import-current',
      { method: 'POST', body: JSON.stringify(payload) }
    ),
  createAccount: (payload: {
    alias?: string
    deviceId: string
    devicePassword: string
    note?: string
    tags?: string
    verify?: boolean
  }) =>
    request<{ account: PublicAccount; warning?: string }>('/api/accounts', {
      method: 'POST',
      body: JSON.stringify(payload)
    }),
  generateAccount: (payload: {
    alias?: string
    note?: string
    tags?: string
    createOnServer?: boolean
  }) =>
    request<{ account: PublicAccount; warning?: string }>('/api/accounts/generate', {
      method: 'POST',
      body: JSON.stringify(payload)
    }),
  startBatchCreate: (payload: {
    count: number
    aliasPrefix: string
    tags?: string
    note?: string
    randomSixDigitName: boolean
    skipTutorials: boolean
    claimLoginReward: boolean
    redeemPermanent: boolean
    completeMissions: boolean
  }) =>
    request<{ jobId: string; items: BatchCreateStatus['items'] }>('/api/accounts/batch-create', {
      method: 'POST',
      body: JSON.stringify(payload)
    }),
  getBatchCreateStatus: () => request<BatchCreateStatus>('/api/accounts/batch-create/status'),
  clearBatchCreate: () => request<{ cleared: boolean }>('/api/accounts/batch-create/clear', { method: 'POST' }),
  updateAccount: (id: string, payload: { alias?: string; note?: string; tags?: string[] | string }) =>
    request<{ account: PublicAccount }>(`/api/accounts/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload)
    }),
  deleteAccount: (id: string) => request<{ deleted: boolean }>(`/api/accounts/${id}`, { method: 'DELETE' }),
  refreshAccount: (id: string) =>
    request<{ account: PublicAccount }>(`/api/accounts/${id}/refresh`, { method: 'POST' }),
  refreshAll: (accountIds?:string[]) =>
    request<{ taskId: string; task: OperationTask }>('/api/accounts/refresh-all', { method: 'POST', body:JSON.stringify({accountIds}) }),
  switchAccount: (id: string, restartGame?: boolean) =>
    request<{
      switched: boolean
      stoppedProcesses: number
      launchedPid: number | null
      warning?: string | null
      account: PublicAccount
    }>(`/api/accounts/${id}/switch`, {
      method: 'POST',
      body: JSON.stringify({ restartGame: restartGame ?? null })
    }),
  linkEmail: (
    id: string,
    payload: {
      action: 'link_two_accounts' | 'create_new_link'
      email: string
      password: string
      allowAutoCreate?: boolean
    }
  ) =>
    request<{ resultText: string; account: PublicAccount }>(`/api/accounts/${id}/link-email`, {
      method: 'POST',
      body: JSON.stringify(payload)
    }),

  // Backups & portable migration
  listBackups: () => request<{ backups: PublicBackup[] }>('/api/backups'),
  createBackupNow: (reason = '手动快照') =>
    request<{ backup: PublicBackup }>('/api/backups/now', {
      method: 'POST',
      body: JSON.stringify({ reason })
    }),
  restoreBackup: (id: string) =>
    request<{ restored: boolean; backup: PublicBackup }>(`/api/backups/${id}/restore`, {
      method: 'POST'
    }),
  deleteBackup: (id: string) => request<{ deleted: boolean }>(`/api/backups/${id}`, { method: 'DELETE' }),
  exportVault: (passphrase: string) =>
    request<{ bundle: string; accountCount: number }>('/api/vault/export', {
      method: 'POST',
      body: JSON.stringify({ passphrase })
    }),
  importVault: (passphrase: string, bundle: string, merge = true) =>
    request<{ added: number; updated: number; total: number }>('/api/vault/import', {
      method: 'POST',
      body: JSON.stringify({ passphrase, bundle, merge })
    }),

  // AFK single-player AI battle manager
  getAfkDashboard: () => request<AfkDashboard>('/api/afk/dashboard'),
  startAfk: (accountId: string, faction: NationFaction, minutes=0, finishMatch=true) =>
    request<{ worker: AfkWorkerState }>(`/api/afk/accounts/${accountId}/start`, {
      method: 'POST',
      body: JSON.stringify({ faction, minutes, finishMatch })
    }),
  batchStartAfk: (accountIds: string[], faction: NationFaction, minutes=0, finishMatch=true) =>
    request<{
      started: AfkWorkerState[]
      count: number
      errors: Array<{ accountId: string; error: string }>
    }>('/api/afk/batch-start', {
      method: 'POST',
      body: JSON.stringify({ accountIds, faction, minutes, finishMatch })
    }),
  stopAfk: (accountId: string) =>
    request<{ worker: AfkWorkerState }>(`/api/afk/accounts/${accountId}/stop`, { method: 'POST' }),
  stopAllAfk: () => request<{ stopped: number }>('/api/afk/stop-all', { method: 'POST' }),
  clearAfkMatches: () => request<{ cleared: boolean }>('/api/afk/matches', { method: 'DELETE' }),
  getAfkLog: (logFile: string, tail = 80) =>
    request<{ logFile: string; totalLines: number; entries: Array<Record<string, unknown>> }>(
      `/api/afk/logs/${encodeURIComponent(logFile)}?tail=${tail}`
    ),
  refreshAfkAccountResources: (accountId: string) =>
    request<{ account: PublicAccount }>(`/api/afk/accounts/${accountId}/refresh-resources`, {
      method: 'POST'
    }),

  // Process & settings
  detectGameExe: () => request<{ candidates: string[] }>('/api/process/detect-exe'),
  stopProcess: () => request<{ stopped: number }>('/api/process/stop', { method: 'POST' }),
  launchProcess: () => request<{ launched: boolean; pid: number }>('/api/process/launch', { method: 'POST' }),
  getSettings: () => request<{ settings: AppSettings }>('/api/settings'),
  updateSettings: (payload: Partial<AppSettings>) =>
    request<{ settings: AppSettings }>('/api/settings', {
      method: 'PATCH',
      body: JSON.stringify(payload)
    })
}
