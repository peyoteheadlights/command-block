"""Skills, Magic and the Origins option for Races in Roleplay and Quests.
Skill levels are read from AuraSkills' or LevelZ's own files, the "Cast
spells" goal waits because no mod keeps a count we can read, and which
Minecraft versions Iron's Spells, Ars Nouveau and Origins have is looked up
on Modrinth (a fake here; nothing leaves the machine)."""

from __future__ import annotations

import json

import pytest

from agent.mods.modrinth import ModrinthNotFound
from agent.mods.sources import SourceError
from agent.quests import roleplay_mods, skillsmagic
from tests import nbt_files
from tests.conftest import build_config
from tests.test_discord import core_of, signed_in
from tests.test_discord_levels import ALEX, call
from tests.test_roleplay_claims import turn_on
from tests.test_roleplay_features import on_quest, player, progress
from tests.test_roleplay_jobs import SidedModrinth

FEATURES = "/api/servers/test/quests/features"
OLD, NEW = "1.21.1", "26.3"
# Each fake project: its loaders, the Minecraft versions it has, and whether
# players must add it too.
PROJECTS = {
    "auraskills": (("paper",), (OLD, NEW), False),
    "magicspells": (("paper",), (OLD,), False),
    "levelz": (("fabric", "neoforge"), (OLD, NEW), True),
    "spell-engine": (("fabric", "neoforge"), (OLD, NEW), True),
    "wizards": (("fabric", "neoforge"), (OLD, NEW), True),
    "irons-spells-n-spellbooks": (("forge", "neoforge"), (OLD,), True),
    "ars-nouveau": (("forge", "neoforge"), (OLD,), True),
    "origins": (("fabric", "forge", "quilt"), (OLD,), True),
    "yungs-better-dungeons": (("fabric", "forge", "neoforge"), (OLD,), True),
}
PLAYER_FILES = {"auraskills": "AuraSkills", "magicspells": "MagicSpells"}


class VersionedModrinth(SidedModrinth):
    """Modrinth with each project's own loaders and Minecraft versions, and
    lists filtered the way the real site filters them."""

    def __init__(self, server_loaders):
        projects = {
            slug: {"project_id": f"P{i:07d}", "title": slug, "versions": [], "mod_id": slug}
            for i, slug in enumerate(PROJECTS)
        }
        super().__init__(projects)
        self.server_loaders = server_loaders
        self.games = {slug: list(found[1]) for slug, found in PROJECTS.items()}
        self.down = False

    def _version(self, slug, number, deps, filename=None):
        return {
            **super()._version(slug, number, deps, filename),
            "loaders": list(PROJECTS[slug][0]),
        }

    def _info(self, slug):
        loaders, _, players = PROJECTS[slug]
        return {
            **super()._info(slug),
            "license": "MIT" if slug == "origins" else "LicenseRef-All-Rights-Reserved",
            "client_side": "required" if players else "unsupported",
            "loaders": list(loaders),
        }

    async def versions(self, id_or_slug, minecraft_version=None, loaders=None):
        if self.down:
            raise SourceError("Modrinth can't be reached.")
        slug = self.by_id.get(id_or_slug, id_or_slug)
        wanted = loaders or self.server_loaders
        if not set(wanted) & set(PROJECTS[slug][0]):
            return []
        out = []
        for game in self.games[slug]:
            if minecraft_version in (None, game):
                version = self._version(slug, f"{game}-1.0", [])
                out.append({**version, "version_id": f"{slug}-{game}", "game_versions": [game]})
        return out

    async def latest_for(self, id_or_slug, minecraft_version, loaders=None, like=None):
        found = await self.versions(id_or_slug, minecraft_version, loaders)
        return found[0] if found else None

    async def download(self, version):
        data, name, sha = await super().download(version)
        slug = self.by_id[version["project_id"]]
        if slug in PLAYER_FILES:
            from tests.test_hangar_and_links import plugin_jar

            data = plugin_jar(PLAYER_FILES[slug], version["version_number"])
        return data, name, sha


def server(tmp_path, monkeypatch, kind, mc=OLD):
    monkeypatch.delenv("MCSC_DISCORD_BOT_TOKEN", raising=False)
    roleplay_mods._cards.clear()
    roleplay_mods._looked_up.clear()
    config = build_config(tmp_path, **{"server.type": kind})
    (config.server_dir / "libraries").mkdir()
    client = signed_in(config, monkeypatch)
    ctx = core_of(client).servers["test"]
    ctx.server.mc_version = mc
    ctx.mods.modrinth = VersionedModrinth(config.server_type.modrinth_loaders)
    return client


@pytest.fixture
def paper(tmp_path, monkeypatch):
    client = server(tmp_path, monkeypatch, "paper")
    yield client
    client.__exit__(None, None, None)


@pytest.fixture
def neoforge(tmp_path, monkeypatch):
    client = server(tmp_path, monkeypatch, "neoforge")
    yield client
    client.__exit__(None, None, None)


@pytest.fixture
def forge(tmp_path, monkeypatch):
    client = server(tmp_path, monkeypatch, "forge")
    yield client
    client.__exit__(None, None, None)


@pytest.fixture
def fabric(tmp_path, monkeypatch):
    client = server(tmp_path, monkeypatch, "fabric")
    yield client
    client.__exit__(None, None, None)


def ctx_of(client):
    return core_of(client).servers["test"]


def options(client, key):
    found = client.get("/api/servers/test/quests").json()
    return {o["key"]: (o["state"], o["reason"]) for o in feature_of(found, key)["options"]}


def feature_of(page, key):
    return next(f for f in page["features"] if f["key"] == key)


def make(client, **wanted):
    return client.post("/api/servers/test/quests", json={"title": "Quest", **wanted})


def joined(client, quest, uuid=ALEX, name="Alex"):
    core = core_of(client)
    player(core, "test", name, uuid)
    on_quest(client, ctx_of(client), quest, uuid)


# ------------------------------------------------------------ reading levels
def test_auraskills_levels_come_from_its_own_file(paper):
    ctx = ctx_of(paper)
    assert skillsmagic.levels(ctx, ALEX) == {}  # hasn't joined since it was added
    folder = ctx.mods.mods_dir / "AuraSkills" / "userdata"
    folder.mkdir(parents=True)
    (folder / f"{ALEX}.yml").write_text(
        "uuid: x\nskills:\n  auraskills/mining:\n    level: 12\n    xp: 30.5\n"
        "  auraskills/farming:\n    level: 3\n    xp: 0.0\n",
        encoding="utf-8",
    )
    assert skillsmagic.levels(ctx, ALEX) == {"mining": 12, "farming": 3}
    (folder / f"{ALEX}.yml").write_text("skills: [not, levels]\n", encoding="utf-8")
    assert skillsmagic.levels(ctx, ALEX) is None  # never a guess
    (folder / f"{ALEX}.yml").write_bytes(b"\xff\xfe: [")
    assert skillsmagic.levels(ctx, ALEX) is None


def test_levelz_level_comes_from_the_player_file(fabric):
    from agent.addons import world_path

    ctx = ctx_of(fabric)
    assert skillsmagic.levels(ctx, ALEX) == {}
    folder = world_path(ctx) / "playerdata"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{ALEX}.dat"
    path.write_bytes(nbt_files.java_level({"XpLevel": 3}, wrap=False))
    assert skillsmagic.levels(ctx, ALEX) is None  # kept somewhere we can't read, not 0
    path.write_bytes(nbt_files.java_level({"Level": 7}, wrap=False))
    assert skillsmagic.levels(ctx, ALEX) == {"level": 7}
    path.write_bytes(b"not nbt")
    assert skillsmagic.levels(ctx, ALEX) is None


# ------------------------------------------------------------ skill quests
def test_a_skill_quest_reads_the_level_once_and_owes_skill_xp(paper):
    turn_on(paper, "skills")
    core = core_of(paper)
    answer = make(
        paper,
        kind="skill",
        goal="Mining",
        count=10,
        rewards=[{"kind": "skill_xp", "skill": "farming", "amount": 250}],
    )
    assert answer.status_code == 200, answer.text
    quest = answer.json()["quests"][-1]
    assert quest["goal"] == "mining"
    joined(paper, quest)
    folder = ctx_of(paper).mods.mods_dir / "AuraSkills" / "userdata"
    folder.mkdir(parents=True)
    path = folder / f"{ALEX}.yml"
    path.write_text("skills:\n  mining:\n    level: 9\n", encoding="utf-8")
    call(paper, core.quests.progress.check)
    call(paper, core.quests.progress.check)
    assert progress(core, quest, ALEX) == (9, None)  # a level, never added up
    path.write_text("skills:\n  mining:\n    level: 11\n", encoding="utf-8")
    call(paper, core.quests.progress.check)
    assert progress(core, quest, ALEX)[0] == 11
    assert progress(core, quest, ALEX)[1] is not None
    owed = [json.loads(r["value"]) for r in core.db.query("SELECT value FROM quest_rewards")]
    assert owed == [{"kind": "skill_xp", "skill": "farming", "amount": 250}]
    command = skillsmagic.PLUGIN_REWARDS["skill_xp"].command
    assert command.format(name="Alex", **owed[0]) == "skills xp add Alex farming 250"


def test_an_unreadable_skills_file_pauses_the_quest(paper):
    turn_on(paper, "skills")
    core = core_of(paper)
    quest = make(paper, kind="skill", goal="mining", count=5).json()["quests"][-1]
    joined(paper, quest)
    folder = ctx_of(paper).mods.mods_dir / "AuraSkills" / "userdata"
    folder.mkdir(parents=True)
    (folder / f"{ALEX}.yml").write_text("skills: 3\n", encoding="utf-8")
    call(paper, core.quests.progress.check)
    board = paper.get("/api/servers/test/quests").json()["quests"]
    assert board[-1]["paused"] == skillsmagic.CANT_CHECK
    assert progress(core, quest, ALEX) == (0, None)


def test_the_levelz_quest_and_reward_on_a_mods_server(fabric):
    card = turn_on(fabric, "skills")
    assert [m["name"] for m in card["mods"]] == ["LevelZ"]
    assert make(fabric, kind="skill", goal="mining", count=5).status_code == 400
    answer = make(
        fabric,
        kind="skill",
        goal="level",
        count=5,
        rewards=[{"kind": "skill_xp", "skill": "level", "amount": 40}],
    )
    assert answer.status_code == 200, answer.text
    assert (
        skillsmagic.MOD_REWARDS["skill_xp"].command.format(name="Alex", skill="level", amount=40)
        == "level Alex add experience 40"
    )


def test_bad_skill_goals_and_rewards_are_refused(paper):
    turn_on(paper, "skills")
    unknown = make(paper, kind="skill", goal="cooking", count=5)
    assert unknown.status_code == 400
    assert "There's no cooking skill here" in unknown.json()["detail"]
    for amount in (0, 10_001, "1; op Alex"):
        bad = make(
            paper,
            kind="skill",
            goal="mining",
            count=5,
            rewards=[{"kind": "skill_xp", "skill": "mining", "amount": amount}],
        )
        assert bad.status_code in (400, 422), amount
    sneaky = make(
        paper,
        kind="skill",
        goal="mining",
        count=5,
        rewards=[{"kind": "skill_xp", "skill": "mining op", "amount": 5}],
    )
    assert sneaky.status_code in (400, 422)
    assert make(paper, kind="skill", goal="mining", count=1001).status_code == 400


# ------------------------------------------------------------ magic
def test_spell_quests_always_wait_and_can_be_approved(fabric):
    turn_on(fabric, "magic")
    core = core_of(fabric)
    quest = make(fabric, kind="spells", count=20).json()["quests"][-1]
    joined(fabric, quest)
    call(fabric, core.quests.progress.check)
    board = fabric.get("/api/servers/test/quests").json()["quests"]
    assert board[-1]["paused"] == skillsmagic.CANT_COUNT_SPELLS
    assert progress(core, quest, ALEX) == (0, None)


def test_the_spell_reward_gives_a_wand_from_the_mod_in_use(fabric):
    card = turn_on(fabric, "magic")
    assert [m["name"] for m in card["mods"]] == ["Spell Engine", "Wizards (RPG Series)"]
    page = fabric.get("/api/servers/test/quests").json()
    assert page["spells"] == list(skillsmagic.SPELL_ITEMS[None])
    good = make(
        fabric, kind="spells", count=5, rewards=[{"kind": "spell", "item": "wizards:wand_fire"}]
    )
    assert good.status_code == 200, good.text
    bad = make(
        fabric,
        kind="spells",
        count=5,
        rewards=[{"kind": "spell", "item": "irons_spellbooks:gold_spell_book"}],
    )
    assert bad.status_code == 400
    assert "wizards:wand_novice" in bad.json()["detail"]
    command = skillsmagic.SPELL_REWARD.command.format(name="Alex", item="wizards:wand_fire")
    assert command == "give Alex wizards:wand_fire 1"


def test_magicspells_on_paper_has_no_spell_reward(paper):
    card = turn_on(paper, "magic")
    assert [m["name"] for m in card["mods"]] == ["MagicSpells"]
    assert paper.get("/api/servers/test/quests").json()["spells"] == []
    bad = make(paper, kind="spells", count=5, rewards=[{"kind": "spell", "item": "stick"}])
    assert bad.status_code == 400
    assert "normal items" in bad.json()["detail"]


# ------------------------------------------------------------ options and versions
def test_options_are_offered_on_1_21_1(forge):
    assert options(forge, "magic") == {
        "irons_spells": ("offered", None),
        "ars_nouveau": ("offered", None),
    }
    assert options(forge, "races") == {"origins": ("offered", None)}


def test_options_are_greyed_on_26_3_until_modrinth_has_a_release(tmp_path, monkeypatch):
    client = server(tmp_path, monkeypatch, "forge", mc=NEW)
    try:
        greyed = ("greyed", "Needs Minecraft 1.21.1")
        assert options(client, "magic") == {"irons_spells": greyed, "ars_nouveau": greyed}
        assert options(client, "races") == {"origins": greyed}
        refused = client.put(f"{FEATURES}/magic", json={"on": True, "mod": "ars_nouveau"})
        assert refused.status_code == 200
        assert refused.json()["card"]["problem"]  # no file for 26.3 to download

        fake = ctx_of(client).mods.modrinth
        fake.games["ars-nouveau"].append(NEW)
        assert options(client, "magic")["ars_nouveau"] == greyed  # checked at most hourly
        for key, (when, *rest) in list(roleplay_mods._looked_up.items()):
            roleplay_mods._looked_up[key] = (when - roleplay_mods.LOOK_UP_TTL - 1, *rest)
        assert options(client, "magic") == {
            "irons_spells": greyed,
            "ars_nouveau": ("offered", None),
        }
    finally:
        client.__exit__(None, None, None)


def test_an_option_for_another_loader_says_which_it_needs(fabric):
    found = options(fabric, "magic")
    assert found["irons_spells"] == ("greyed", "Needs Forge or NeoForge")
    assert found["ars_nouveau"] == ("greyed", "Needs Forge or NeoForge")
    assert options(fabric, "races") == {"origins": ("offered", None)}


def test_options_say_unknown_when_modrinth_cant_be_reached(neoforge):
    ctx_of(neoforge).mods.modrinth.down = True
    found = options(neoforge, "magic")
    assert {state for state, _ in found.values()} == {"unknown"}
    ctx_of(neoforge).mods.modrinth.down = False
    assert options(neoforge, "magic") == found  # not asked again on every page load
    for key, (when, *rest) in list(roleplay_mods._looked_up.items()):
        roleplay_mods._looked_up[key] = (when - roleplay_mods.RETRY_TTL - 1, *rest)
    assert options(neoforge, "magic")["ars_nouveau"] == ("offered", None)  # tried again


def test_a_mod_modrinth_doesnt_list_says_so(neoforge):
    fake = ctx_of(neoforge).mods.modrinth
    real = fake.versions

    async def versions(slug, *args, **kwargs):
        if slug == "ars-nouveau":
            raise ModrinthNotFound("Modrinth has no project ars-nouveau.")
        return await real(slug, *args, **kwargs)

    fake.versions = versions
    found = options(neoforge, "magic")
    assert found["ars_nouveau"] == ("unknown", "Modrinth doesn't list this mod right now.")
    assert found["irons_spells"] == ("offered", None)


def test_plugin_servers_have_no_options(paper):
    assert options(paper, "magic") == {}
    answer = paper.put(f"{FEATURES}/magic", json={"on": True, "mod": "ars_nouveau"})
    assert answer.status_code == 400
    assert "no option called ars_nouveau" in answer.json()["detail"]


def test_the_card_shows_license_and_loaders(neoforge):
    answer = neoforge.put(f"{FEATURES}/magic", json={"on": True, "mod": "irons_spells"})
    row = answer.json()["card"]["mods"][0]
    assert answer.json()["card"]["option"] == "irons_spells"
    assert (row["name"], row["license"], row["loaders"]) == (
        "Iron's Spells 'n Spellbooks",
        "All rights reserved",
        "Forge or NeoForge",
    )
    assert row["players_need"] is True and row["java_only"] is False  # no Geyser


def test_java_only_is_marked_on_geyser(fabric):
    ctx = ctx_of(fabric)
    ctx.config.set("server.crossplay", True)
    assert roleplay_mods.crossplay(ctx)
    card = fabric.put(f"{FEATURES}/races", json={"on": True, "mod": "origins"}).json()["card"]
    row = card["mods"][0]
    assert (row["license"], row["loaders"]) == ("MIT", "Fabric, Forge or Quilt")
    assert row["players_need"] is True and row["java_only"] is True


# ------------------------------------------------------------ Origins
def test_origins_runs_races_and_our_stats_step_aside(fabric):
    card = fabric.put(f"{FEATURES}/races", json={"on": True, "mod": "origins"}).json()["card"]
    installed = fabric.post(f"{FEATURES}/races/install", json={"card": card["id"]})
    assert installed.status_code == 200, installed.text
    page = installed.json()
    assert feature_of(page, "races")["on"] is True
    assert options(fabric, "races") == {"origins": ("in_use", None)}
    ctx = ctx_of(fabric)
    assert roleplay_mods.chosen(ctx, "races") == "origins"
    from agent.quests import characters

    assert characters.wanted_stats(ctx, ALEX) == {}
    assert fabric.get("/api/servers/test/quests").json()["races"]["origins"] is True
    # Another option while it's on is refused; off and on again is how
    other = fabric.put(f"{FEATURES}/magic", json={"on": True, "mod": "origins"})
    assert other.status_code == 400
    plain = fabric.put(f"{FEATURES}/races", json={"on": True})  # built-in races on top
    assert plain.status_code == 400
    assert plain.json()["detail"] == "Turn Races off first to change what it uses."
    builtin = fabric.put(f"{FEATURES}/races", json={"on": False})
    assert builtin.status_code == 200, builtin.text
    assert roleplay_mods.chosen(ctx, "races") == "origins"  # kept for turning on again
    assert not characters.from_origins(ctx)  # but Races is off, so Origins isn't used
    assert fabric.get("/api/servers/test/quests").json()["races"]["origins"] is False
    back = fabric.put(f"{FEATURES}/races", json={"on": True})
    assert back.status_code == 200, back.text
    assert roleplay_mods.chosen(ctx, "races") is None
    assert fabric.get("/api/servers/test/quests").json()["races"]["origins"] is False


def test_a_different_option_while_on_is_refused(fabric):
    assert fabric.put(f"{FEATURES}/races", json={"on": True}).status_code == 200  # built in
    answer = fabric.put(f"{FEATURES}/races", json={"on": True, "mod": "origins"})
    assert answer.status_code == 400
    assert answer.json()["detail"] == "Turn Races off first, then turn it on with Origins."


def test_a_new_option_forgets_what_the_old_one_added(neoforge):
    ctx = ctx_of(neoforge)
    ctx.db.set_setting(
        roleplay_mods.SETTING,
        {
            "magic": {
                "uses": ["irons_spellbooks"],
                "added": ["irons_spellbooks"],
                "option": "irons_spells",
            }
        },
    )
    roleplay_mods.note_here(ctx, "magic", None)
    saved = roleplay_mods.uses(ctx)["magic"]
    assert (saved["added"], saved["option"]) == ([], None)


def test_a_mod_name_that_is_too_long_is_refused(neoforge):
    answer = neoforge.put(f"{FEATURES}/magic", json={"on": True, "mod": "x" * 41})
    assert answer.status_code == 422
