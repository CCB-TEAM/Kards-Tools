"""Build a private, version-checked adapter without editing either upstream installation."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
BASE=ROOT/"data/offline-core"
KT=ROOT/"data/kardstool-local/console-v2"
OUT=BASE/"pilot"
ENGINE=OUT/"bin/jj-pilot.exe"

def edit(source,old,new):
    if source.count(old)!=1:
        raise RuntimeError("上游版本不匹配，未启用接管 "+old[:65])
    return source.replace(old,new)

def rust():
    core=BASE/"source/core"
    tree=OUT/"core"
    for sub in ("src","rng","engine","kards_core","rules"):
        shutil.copytree(core/sub,tree/sub,dirs_exist_ok=True,ignore=shutil.ignore_patterns("target",".git"))
    for p in ("Cargo.toml","Cargo.lock","LICENSE"):
        shutil.copy2(core/p,tree/p)
    # Use exactly the offline adapter's slot, secondary target and choice enumeration.
    legal=(ROOT/"client/offline/src/game.rs").read_text("utf-8").split("pub fn snapshot(")[0]
    legal=edit(legal,"use kards_match_core::rules::*;","use headless_core::*;")
    legal=edit(legal,"use serde_json::{json, Value};","")
    (tree/"src/jj_legal.rs").write_text(legal,encoding="utf-8")
    path=tree/"src/ai.rs"
    src=path.read_text("utf-8")
    start="    pub fn plan(&self, ai: &Ai) -> Result<Option<(String, Map<String, Value>, i32)>, String> {"
    src=edit(src,start,start+"""
        self.plan_selected(ai,None)
    }

    pub(crate) fn manual_options(&self, ai: &Ai) -> Result<Value,String> {
        if self.awaiting_start || self.finished() { return Ok(Value::Null); }
        let options=jj_legal::actions(&ai.core,&self.state)?;
        let mut offers: Vec<String> = Vec::new();
        if let Some(prompt)=self.state.battle.as_ref().and_then(|b|b.pending_selection.as_ref())
            .and_then(|s|s.pending.prompt.as_ref()) {
            use headless_core::selection::Candidate;
            for item in &prompt.candidates {
                offers.push(match item {
                    Candidate::Instance(id) => self.card(*id)?.definition.clone(),
                    Candidate::Definition(name) => name.clone(),
                });
            }
        }
        Ok(serde_json::json!({"plays":options,"offers":offers}))
    }

    pub(crate) fn plan_selected(&self,ai:&Ai,pick:Option<jj_legal::Play>)
        -> Result<Option<(String,Map<String,Value>,i32)>,String> {""")
    src=edit(src,"        let Some((cmd, choice)) = ai.core.think_with_choice(&self.state)? else { return Ok(None) };","""
        let slot = pick.as_ref().and_then(|p|p.slot);
        let (cmd,choice) = if let Some(p)=pick {
            if !jj_legal::actions(&ai.core,&self.state)?.contains(&p) {
                return Err("stale or illegal manual selection".into());
            }
            (p.cmd,p.choice)
        } else {
            let Some(pair)=ai.core.think_with_choice(&self.state)? else { return Ok(None) };
            pair
        };""")
    src=edit(src,"        Ok(Some((kind.into(), data, pid)))","""        if let Some(pos) = slot {
            if matches!(kind, "PC" | "ML") { data.insert("1".into(),s(pos)); }
        }
        Ok(Some((kind.into(), data, pid)))""")
    path.write_text(src+'\npub(crate) mod jj_legal { include!("jj_legal.rs"); }\n',encoding="utf-8")
    path=tree/"src/afk_bridge.rs"
    src=path.read_text("utf-8")
    shutil.copyfile(HERE/"deck.rs",tree/"src/jj_deck.rs")
    src='#[path="jj_deck.rs"] mod jj_deck;\n'+src
    src=edit(src,"    let mut game = None;","    let mut game = None;\n    let mut roster = None;")
    src=edit(src,"                    return handle(&ai, &mut game, &mut player, &mut insertion, &mut checkpoints, request);",
             """                    let side = match &request {
                        Request::Init { match_data, player_id, .. } => Some(
                            if *player_id == match_data.player_id_left { headless_core::Side::Left }
                            else { headless_core::Side::Right }),
                        _ => None,
                    };
                    let reply = handle(&ai, &mut game, &mut player, &mut insertion, &mut checkpoints, request)?;
                    if let (Some(side), Some(mirror)) = (side, &game) {
                        roster = Some(jj_deck::Roster::new(&mirror.state, side));
                    }
                    return Ok(reply);""")
    src=edit(src,'                                value["board"] = board;', '''                                value["board"] = board;
                                if let Some(known) = &mut roster {
                                    let own = known.observe(&mirror.state,&mut value["board"]);
                                    value["board"]["ownDeck"] = own;
                                }''')
    src=edit(src,"    Plan { action_id: i32 },","""    Options,
    Plan { action_id: i32, #[serde(default)] pick: Option<crate::ai::jj_legal::Play> },""")
    src=edit(src,"        Request::Plan { action_id } => {","""        Request::Options => {
            let game=game.as_ref().ok_or("opening was not initialized")?;
            if Some(game.active_player_id()) != *player { return Ok(Value::Null); }
            game.manual_options(ai)
        }
        Request::Plan { action_id, pick } => {""")
    src=edit(src,"game.plan(ai)?.ok_or","game.plan_selected(ai,pick)?.ok_or")
    path.write_text(src,encoding="utf-8")
    env=dict(os.environ,CARGO_TARGET_DIR=str(OUT/"target"),CARGO_PROFILE_RELEASE_OPT_LEVEL="2",CARGO_BUILD_JOBS="8")
    cargo=BASE/"cargo/bin/cargo.exe"
    if cargo.is_file():
        env.update(CARGO_HOME=str(BASE/"cargo"),RUSTUP_HOME=str(BASE/"rustup"))
        env["PATH"]=str(cargo.parent)+os.pathsep+env["PATH"]
    subprocess.run([cargo if cargo.is_file() else "cargo","build","--release","--offline","--locked","--bin","kards-core"],
                   env=env,cwd=tree,check=True)
    ENGINE.parent.mkdir(exist_ok=True)
    shutil.copyfile(OUT/"target/release/kards-core.exe",ENGINE)

def console():
    """Place a small patch at the planning and commit boundaries of the pinned worker."""
    source=KT/"kards_tools"
    target=OUT/"kards_tools"
    target.mkdir(parents=True,exist_ok=True)
    for name,digest in {
        "afk_manager.py":"c955b1e1560178faa5dd6b9c6f76718bc5a19c45a96912f6521601a860d85e2c",
        "afk_match.py":"475f7df068055dce399e8b7e977ceeb8fd1a451a58006517b2e5a805034216ff",
        "models.py":"9caffde8209d930844c97c0707909fc338f802b58433f7c18c79c0ea9fb6e809",
        "routes.py":"2a395302b8aa771efd43e11c614201b761845490fcb92367bd1593540e2de472",
    }.items():
        if sha256((source/name).read_bytes().replace(b"\r\n",b"\n")).hexdigest()!=digest:
            raise RuntimeError("Kards-Tools 版本变化，请核对 "+name)
    for p in source.glob("*.py"):
        if p.name not in ("afk_match.py","afk_manager.py","models.py","routes.py"):
            shutil.copyfile(p,target/p.name)
    (target/"data").mkdir(exist_ok=True)
    shutil.copyfile(source/"data/national_levels.json",target/"data/national_levels.json")
    models=edit((source/"models.py").read_text("utf-8"),"class StartAfkRequest(CamelModel):",
                "class StartAfkRequest(CamelModel):\n    jj: dict | None = None")
    routes=edit((source/"routes.py").read_text("utf-8"),"body.finish_match if body else True)",
                "body.finish_match if body else True, jj=body.jj if body else None)")
    routes=edit(routes,"body.minutes, body.finish_match, vault))","body.minutes, body.finish_match, vault, jj=body.jj))")
    manager=(source/"afk_manager.py").read_text("utf-8")
    # Never retry a failed match, even for an unlimited assignment.
    manager=edit(manager,"MAX_CONSECUTIVE_MATCH_FAILURES = 15","MAX_CONSECUTIVE_MATCH_FAILURES = 1")
    # An existing game may belong to another client. Never clear it to start a new one.
    existing=manager.index('                        rec_json = rec_resp.json()')
    checked=manager.index('                    elif rec_resp.status_code not in',existing)
    manager=edit(manager,manager[existing:checked],'''                        last_player_id = None
                        raise MatchError("检测到已有对局或无法确认空闲，已取消新匹配。请回到原来的战场。")
''')
    manager=edit(manager,"MAX_AFK_MATCHES = 200",'''from client.control.policy import Sessions, identity
from client.control import matching
from client.control.history import PublicReplay

sessions = Sessions(get_data_dir() / "jj-sessions.json")
MAX_AFK_MATCHES = 200''')
    manager=edit(manager,'            deck_id, deck_name = _pick_random_deck_for_faction(decks, norm_faction, account_id)',
                 '''            if stop_event.is_set() or deadline_reached(account_id):
                break
            try:
                choices = matching.options(account_id, player_id, norm_faction, decks)
                deck_id,deck_name,requested,extra = sessions.draw(account_id,choices)
            except ValueError as exc:
                raise MatchError(str(exc)) from None
            queue_name = matching.LABELS[requested]''')
    manager=edit(manager,'report("queue", deckId=deck_id, deckName=deck_name)',
                 'report("queue", deckId=deck_id, deckName=deck_name, requestedQueue=requested)')
    manager=edit(manager,'加入排行匹配 (','加入{queue_name} (')
    manager=edit(manager,'加入排行匹配失败','加入{queue_name}失败')
    manager=edit(manager,'"extra_data": " validate_turn_switches:1 ",','"extra_data": extra,')
    manager=edit(manager,'                            last_headers = headers\n                            ws_keepalive.update_jwt(jwt)',
                 '''                            if profile.player_id != player_id:
                                raise MatchError("账号角色已变化，匹配已停止")
                            last_headers = headers
                            ws_keepalive.update_jwt(jwt)''')
    manager=edit(manager,'                        match_id, snapshot = starting',
                 '''                        match_id, snapshot = starting
                        confirmed = matching.reported_mode(snapshot)
                        if confirmed:
                            sessions.confirm(account_id,confirmed)
                            if confirmed != requested:
                                raise MatchError("开局模式与请求不符，已停止托管，请手动检查")''')
    manager=edit(manager,"finish_match=True, vault=None)","finish_match=True, vault=None, *, jj=None)")
    manager=edit(manager,"        stop_event = threading.Event()",'''        try:
            sessions.queue(account_id, identity(account), norm_faction, jj)
        except Exception:
            release(account_id)
            raise
        stop_event = threading.Event()''')
    # Replace the legacy timeout (which could stop a live game) with between-game checks.
    start=manager.index('        worker_state.update(deadline=time.time()')
    end=manager.index('    t = threading.Thread(',start)
    manager=edit(manager,manager[start:end],'''        worker_state.update(deadline=None,finishMatch=True)
        _workers[account_id] = worker_state

    def run(**kwargs):
        global _active_count
        try:
            if stop_event.is_set():
                _update_worker(account_id,status="stopped",phase="已停止")
                return
            sessions.grant(account_id)
            _update_worker(account_id,startedAt=_now_iso())
            _afk_thread_entry(**kwargs)
        except OSError:
            _update_worker(account_id,status="error",phase="托管已停止",lastError="无法保存本地进度")
        finally:
            with _afk_lock:
                try:
                    sessions.release(account_id, error=worker_state["status"]=="error", cancelled=stop_event.is_set())
                finally:
                    release(account_id)
                    _active_count -= 1
                    _dispatch_unlocked()

''')
    manager=edit(manager,'            _workers[account_id].update(status="error", phase="无法启动", lastError=str(err))',
                 '            _workers[account_id].update(status="error", phase="无法启动", lastError=str(err))\n            sessions.release(account_id, error=True)')
    cancelled='            _workers[account_id].update(status="stopped",phase="排队已取消")'
    assert manager.count(cancelled)==2
    manager=manager.replace(cancelled,cancelled+'\n            sessions.release(account_id, cancelled=True)')
    manager=edit(manager,'    with _afk_lock:\n        deadline = _workers.get(account_id, {}).get("deadline")\n    return bool(deadline and time.time() >= deadline)',
                 '    return sessions.done(account_id)')
    manager=edit(manager,'                        if deadline_reached(account_id):\n                            break\n                        report("queue",',
                 '                        if stop_event.is_set() or deadline_reached(account_id):\n                            break\n                        report("queue",')
    manager=edit(manager,'                            ws_keepalive.update_jwt(jwt)\n                            lobby_resp',
                 '                            ws_keepalive.update_jwt(jwt)\n                            if stop_event.is_set() or deadline_reached(account_id):\n                                break\n                            lobby_resp')
    manager=edit(manager,'            if stop_event.is_set():\n                break\n\n            _update_worker(account_id, phase=f"等待',
                 '''            if not sessions.settled(account_id,match_id,pilot.mode=="manual") or stop_event.is_set():
                break

            _update_worker(account_id, phase=f"等待''')
    manager=edit(manager,'        "runningCount": running_count,','        "runningCount": running_count,\n        "jj": sessions.view(),')
    manager=edit(manager,'        event = {"id": action_id, "actor": actor, "kind": kind, "turn": board["turn"]}',
                 '''        event = {"id":action_id,"actor":actor,"kind":kind,"turn":board["turn"],
                 "drawChanges":(board.get("ownDeck") or {}).get("changes",[])}
        if previous.get("revision")==action_id-1:
            old_decks={p["side"]:p["deck"] for p in previous["players"]}
            event["deckCounts"]={p["side"]:[old_decks.get(p["side"]),p["deck"]] for p in board["players"]
                                if p["deck"]!=old_decks.get(p["side"])}''')
    manager=edit(manager,'*previous.get("events", [])[:19]', '*previous.get("events", [])')
    manager=edit(manager,'            context = {}\n            log_dir', '            context = {}\n            replay = PublicReplay()\n            log_dir')
    manager=edit(manager,'            _publish_board(account_id, context.get("matchId"), **details)',
                 '            _publish_board(account_id, context.get("matchId"), **details)\n            replay.observe(get_battle_view(account_id))')
    manager=edit(manager,'            report("recorded", result=post_summary, xp_gained=xp_gain_num)',
                 '''            report("recorded", result=post_summary, xp_gained=xp_gain_num, controller=pilot.mode)
            saved_replay = replay.save(get_data_dir(),account_id,match_id)''')
    manager=edit(manager,'                    "result": post_summary,','''                    "result": post_summary,
                    "jjReplay": saved_replay,
                    "jjQueue": requested, "jjConfirmedQueue": confirmed,
                    "jjManual": pilot.mode=="manual",''')
    block=manager[manager.index("                        finished = await play_match("):manager.index("                    if not finished:",manager.index("                        finished = await play_match("))]
    manager=edit(manager,block,"                        from client.control import hub\n"
                               "                        with hub.attach(account_id,match_id,bridge) as pilot:\n"+
                               "".join("    "+s for s in block.splitlines(keepends=True)))
    src=(source/"afk_match.py").read_text("utf-8")
    src=edit(src,'not in {"battle", "training"}','not in {"battle", "training", "classic", "unranked", "ranked"}')
    # Only the local rule engine uses the common battle format. Preserve the original
    # match type in server actions, end-match packets and history.
    assert src.count('engine.call("init", match_data=match,')==2
    src=src.replace('engine.call("init", match_data=match,',
                    'engine.call("init", match_data={**match, "match_type":"battle"} if match["match_type"] in ("classic","unranked","ranked") else match,')
    src=edit(src,"stdin=asyncio.subprocess.PIPE,","limit=4*1024*1024, stdin=asyncio.subprocess.PIPE,")
    src=edit(src,'        report("reconnect_start", **reconnect_info)',
             '        engine.pilot.reconnect()\n        report("reconnect_start", **reconnect_info)')
    src=edit(src,"            cursor += 1","            engine.pilot.observed(cursor)\n            cursor += 1")
    src=edit(src,'        plan = await engine.call("plan", action_id=cursor)',"""        plan, pilot_ticket = await engine.pilot.decide(engine,cursor)
        if plan is None:
            await asyncio.sleep(0.20)
            continue""")
    src=edit(src,'            await asyncio.sleep(delay)','            await engine.pilot.delay(pilot_ticket,delay)')
    src=edit(src,'        report("submit", action_id=cursor,',"""        if not engine.pilot.commit(pilot_ticket,cursor):
            continue
        report("submit", action_id=cursor,""")
    for name,txt in (("afk_manager.py",manager),("afk_match.py",src),("models.py",models),("routes.py",routes)):
        compile(txt,name,"exec")
        (target/name).write_text(txt,encoding="utf-8")

if __name__=="__main__":
    console()
    rust()
