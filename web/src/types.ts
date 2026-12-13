export interface NationLevels {
  britain: number
  germany: number
  japan: number
  soviet: number
  usa: number
}

export interface AccountProfile {
  userId: number
  playerId: number
  playerName: string
  playerTag: number
  email: string | null
  linkerAccount: string | null
  emailVerified: boolean
  gold: number
  diamonds: number
  dust: number
  draftAdmissions: number
  stars: number
  isOfficer: boolean
  seasonId: number
  seasonWins: number
  claimableCrateLevel: number
  tutorialsDone: number
  tutorialsFinished: string[]
  showEula: boolean
  newPlayerLoginReward?: {
    day: number
    reset: string
    seconds: number
    claimable: boolean
  } | null
  nations: NationLevels
  nationsClaimed: NationLevels
  nationsXp: NationLevels
  unopenedPacksCount?: number | null
  pendingMissionsCount?: number | null
  lastLogonDate: string | null
  refreshedAt: string
}

export interface PublicAccount {
  id: string
  alias: string
  note: string
  tags: string[]
  deviceIdMasked: string
  deviceIdHash: string
  hasPassword: boolean
  isActive: boolean
  createdAt: string
  updatedAt: string
  lastSwitchedAt: string | null
  profile?: AccountProfile | null
}

export interface PublicBackup {
  id: string
  createdAt: string
  reason: string
  deviceIdMasked: string
  accountAlias?: string | null
}

export interface AppSettings {
  build: string
  language: string
  apiKey: string
  autoBackupOnSwitch: boolean
  gameExePath: string
  gameLaunchArgs: string
  autoRestartOnSwitch: boolean
  afkMatchIntervalSeconds: number
}

export interface MachineStatus {
  registry: {
    exists: boolean
    hasCredentials: boolean
    deviceIdMasked: string | null
    deviceIdHash: string | null
    matchedAccountId: string | null
    matchedAccountAlias: string | null
  }
  process: {
    running: boolean
    processes: Array<{ pid: number; name: string; exe?: string | null }>
  }
  accountCount: number
  backupCount: number
}

export interface DailyMission {
  id: number
  mission_id: string
  slot: number
  counter: number
  canceled: boolean
  completed_date: string | null
  create_date: string
}

export interface PlayerPack {
  id: number
  card_set: string
  create_date: string
  date_opened: string | null
}

export interface PlayerDeck {
  id: number
  name: string
  main_faction: string
  ally_faction: string
  deck_code: string
  favorite: boolean
  last_played?: string | null
}

export interface PlayerStat {
  stat_name: string
  stat_int: number
}

export interface FreeStoreOffer {
  offerId: number
  groupId: number | null
  group: number | null
  offerName: string
  title: string
  description: string
  purchased: number
  limit: number | null
  claimable: boolean
  items: Array<{ data?: Record<string, unknown>; qty?: number }>
}

export interface ClaimableNation {
  key: keyof NationLevels
  faction: string
  currentLevel: number
  claimedLevel: number
  nextLevel: number
}

export interface CurrentOverview {
  hasCredentials: boolean
  deviceIdMasked?: string
  matchedAccountId: string | null
  matchedAccountAlias: string | null
  profile: AccountProfile | null
  stats: PlayerStat[]
  missions: DailyMission[]
  packs: PlayerPack[]
  decks: PlayerDeck[]
  freeOffers: FreeStoreOffer[]
  claimableNations: ClaimableNation[]
}

export interface CustomScriptMeta {
  fileName: string
  name: string
  description: string
}

export interface BatchCreateItem {
  id: string
  jobId: string
  tempAlias: string
  status: 'queued' | 'running' | 'done' | 'error'
  percent: number
  stageText: string
  accountId: string | null
  error: string | null
}

export interface BatchCreateStatus {
  active: boolean
  items: BatchCreateItem[]
}

export interface OperationTaskItem {
  alias: string
  ok: boolean
  summary?: string
  details?: string[]
  result?: unknown
  error?: string | null
}

export interface OperationTask {
  id: string
  type: string
  title: string
  status: 'running' | 'done' | 'partial' | 'error'
  total: number
  completed: number
  succeeded: number
  failed: number
  percent: number
  currentText: string
  createdAt: string
  finishedAt: string | null
  items: OperationTaskItem[]
}

export type NationFaction = 'germany' | 'britain' | 'japan' | 'soviet' | 'usa'

export interface NationProgress {
  faction: NationFaction
  factionName: string
  level: number
  claimedLevel: number
  unclaimedCount: number
  currentXp: number
  xpRequired: number
  xpPercent: number
  nextLevel: number
  nextReward: string
}

export interface AfkWorkerState {
  deadline?: number | null
  finishMatch?: boolean
  accountId: string
  alias: string
  faction?: NationFaction
  factionName?: string
  status: 'running' | 'stopping' | 'stopped' | 'error'
  matchesCompleted: number
  totalXpGained?: number
  currentMatchId: number | null
  currentDeckId?: number | null
  currentDeckName?: string | null
  nationProgress?: NationProgress | null
  phase: string
  elapsedSeconds: number
  startedAt: string
  lastMatchAt: string | null
  lastError: string | null
  currentLogFile?: string | null
}

export interface AfkMatchRecord {
  id: string
  accountId: string
  alias: string
  faction?: NationFaction
  factionName?: string
  matchId: number | null
  deckId: number | null
  deckName?: string | null
  xpGained?: number
  startedAt: string
  finishedAt: string
  durationSeconds: number
  ok: boolean
  result: string
  error: string | null
  logFile?: string | null
}

export interface AfkDashboard {
  runningCount: number
  workers: AfkWorkerState[]
  matches: AfkMatchRecord[]
}

export type NavTab = 'plans' | 'codes' | 'current' | 'scripts' | 'accounts' | 'afk' | 'history' | 'backups' | 'settings'
