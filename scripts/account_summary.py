NAME = "账号资产与待办摘要"
DESCRIPTION = "查询当前账号的资源、未开卡包与每日任务进度并输出摘要"


async def run(ctx):
    p = ctx.profile
    ctx.log(f"玩家: {p.player_name}#{p.player_tag} (PID={ctx.player_id})")
    ctx.log(f"资源: 金币 {p.gold} | 钻石 {p.diamonds} | 粉尘 {p.dust} | 门票 {p.draft_admissions}")

    packs = await ctx.get(f"/players/{ctx.player_id}/packs")
    missions_resp = await ctx.get(f"/players/{ctx.player_id}/dailymissions")
    missions = missions_resp.get("missions", []) if isinstance(missions_resp, dict) else []
    pending = [m for m in missions if not m.get("completed_date") and not m.get("canceled")]

    ctx.log(f"未开启卡包: {len(packs)} 个 | 待完成每日任务: {len(pending)} 个")
    return {
        "gold": p.gold,
        "diamonds": p.diamonds,
        "unopenedPacks": len(packs),
        "pendingMissions": len(pending),
    }
