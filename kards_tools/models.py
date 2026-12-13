from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr
from pydantic.alias_generators import to_camel


class CamelModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )


class NationLevels(CamelModel):
    britain: int = 0
    germany: int = 0
    japan: int = 0
    soviet: int = 0
    usa: int = 0


class NewPlayerLoginReward(CamelModel):
    day: int = 0
    reset: str = ""
    seconds: int = 0
    claimable: bool = False


class AccountProfile(CamelModel):
    user_id: int
    player_id: int
    player_name: str = "<anon>"
    player_tag: int = 0
    email: str | None = None
    linker_account: str | None = None
    email_verified: bool = False
    gold: int = 0
    diamonds: int = 0
    dust: int = 0
    draft_admissions: int = 0
    stars: int = 0
    is_officer: bool = False
    season_id: int = 0
    season_wins: int = 0
    claimable_crate_level: int = 0
    tutorials_done: int = 0
    tutorials_finished: list[str] = Field(default_factory=list)
    show_eula: bool = False
    new_player_login_reward: NewPlayerLoginReward | None = None
    nations: NationLevels = Field(default_factory=NationLevels)
    nations_claimed: NationLevels = Field(default_factory=NationLevels)
    nations_xp: NationLevels = Field(default_factory=NationLevels)
    unopened_packs_count: int | None = None
    pending_missions_count: int | None = None
    last_logon_date: str | None = None
    refreshed_at: str


class StoredAccount(CamelModel):
    id: str
    alias: str
    note: str = ""
    tags: list[str] = Field(default_factory=list)
    device_id: str
    device_password: str
    created_at: str
    updated_at: str
    last_switched_at: str | None = None
    profile: AccountProfile | None = None


class PublicAccount(CamelModel):
    id: str
    alias: str
    note: str = ""
    tags: list[str] = Field(default_factory=list)
    device_id_masked: str
    device_id_hash: str
    has_password: bool
    is_active: bool
    created_at: str
    updated_at: str
    last_switched_at: str | None = None
    profile: AccountProfile | None = None


class RegistryBackup(CamelModel):
    id: str
    created_at: str
    reason: str
    device_id: str
    device_password: str
    account_alias: str | None = None


class PublicBackup(CamelModel):
    id: str
    created_at: str
    reason: str
    device_id_masked: str
    account_alias: str | None = None


class AppSettings(CamelModel):
    build: str = "Kards 1.62.28752.launcher"
    language: str = "zh-Hans"
    api_key: str = ""
    auto_backup_on_switch: bool = True
    game_exe_path: str = ""
    game_launch_args: str = ""
    auto_restart_on_switch: bool = False
    afk_match_interval_seconds: int = 5


class VaultData(CamelModel):
    _snapshot: dict | None = PrivateAttr(default=None)
    _revision: bytes | None = PrivateAttr(default=None)
    version: int = 1
    accounts: list[StoredAccount] = Field(default_factory=list)
    backups: list[RegistryBackup] = Field(default_factory=list)
    settings: AppSettings = Field(default_factory=AppSettings)


class RegistrySnapshot(CamelModel):
    exists: bool
    device_id: str | None = None
    device_password: str | None = None


class ProcessInfo(CamelModel):
    pid: int
    name: str
    exe: str | None = None


class ProcessStatus(CamelModel):
    running: bool
    processes: list[ProcessInfo] = Field(default_factory=list)


class ImportCurrentRequest(CamelModel):
    alias: str = ""
    note: str = ""
    tags: list[str] | str = Field(default_factory=list)
    verify: bool = True


class CreateAccountRequest(CamelModel):
    alias: str = ""
    device_id: str
    device_password: str
    note: str = ""
    tags: list[str] | str = Field(default_factory=list)
    verify: bool = False


class GenerateAccountRequest(CamelModel):
    player_name: str = Field(default="",max_length=128)
    group: str = ""
    alias: str = ""
    note: str = ""
    tags: list[str] | str = Field(default_factory=list)
    create_on_server: bool = False


class UpdateAccountRequest(CamelModel):
    alias: str | None = None
    note: str | None = None
    tags: list[str] | str | None = None


class SwitchAccountRequest(CamelModel):
    restart_game: bool | None = None


class LinkEmailRequest(CamelModel):
    action: Literal["link_two_accounts", "create_new_link"]
    email: str
    password: str
    allow_auto_create: bool = False


class FinishMissionRequest(CamelModel):
    mission_id: int
    counter: int = 0


class ClaimNationRewardRequest(CamelModel):
    faction: str
    level: int


class ClaimStoreFreeRequest(CamelModel):
    offer_id: int | None = None
    group_id: int | None = None
    group: int | None = None


class OpenPackRequest(CamelModel):
    pack_id: int


class RedeemRequest(CamelModel):
    code: str


class BatchAccountsRequest(CamelModel):
    account_ids: list[str] | None = None


class BatchCreateAccountsRequest(CamelModel):
    group: str = ""
    count: int = Field(default=1, ge=1, le=50)
    alias_prefix: str = "小号"
    tags: list[str] | str = Field(default_factory=list)
    note: str = ""
    random_six_digit_name: bool = True
    skip_tutorials: bool = True
    claim_login_reward: bool = True
    redeem_permanent: bool = True
    complete_missions: bool = True


class RedeemBatchRequest(CamelModel):
    codes: list[str]
    account_ids: list[str] | None = None


class RunCustomScriptRequest(CamelModel):
    script_name: str
    target: Literal["current", "selected"] = "current"
    account_ids: list[str] | None = None


class ExportVaultRequest(CamelModel):
    passphrase: str


class ImportVaultRequest(CamelModel):
    passphrase: str
    bundle: str
    merge: bool = True


class BackupNowRequest(CamelModel):
    reason: str = "手动快照"


class UpdateSettingsRequest(CamelModel):
    build: str | None = None
    language: str | None = None
    api_key: str | None = None
    auto_backup_on_switch: bool | None = None
    game_exe_path: str | None = None
    game_launch_args: str | None = None
    auto_restart_on_switch: bool | None = None
    afk_match_interval_seconds: int | None = None


class StartAfkRequest(CamelModel):
    minutes: int = Field(default=0, ge=0, le=525600)
    finish_match: bool = True
    faction: Literal["germany", "britain", "japan", "soviet", "usa"]


class BatchStartAfkRequest(StartAfkRequest):
    account_ids: list[str] = Field(min_length=1)
    faction: Literal["germany", "britain", "japan", "soviet", "usa"] = "germany"
