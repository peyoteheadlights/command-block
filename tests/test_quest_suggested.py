"""Suggested quests: ready-made quests from the mods in the mods folder
(their advancements and the items those advancements show) and from the
Roleplay features that are on. Add only fills the new quest form; Dismiss
hides one for good."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from agent.quests import modquests
from tests.test_discord import core_of
from tests.test_helpers import add_helper
from tests.test_quests_chat import agent  # noqa: F401
from tests.test_roleplay_claims import turn_on
from tests.test_roleplay_skills_magic import fabric, paper  # noqa: F401

ROOT = Path(__file__).parent.parent
PAGE = "/api/servers/test/quests"
DISMISS = f"{PAGE}/suggested/dismiss"


def advancement(title, parent="gems:root", frame="task", icon="gems:ruby", hidden=False):
    return {
        "parent": parent,
        "display": {
            "title": {"translate": f"advancements.gems.{title}.title"},
            "description": {"text": f"Do the {title} thing"},
            "icon": {"id": icon},
            "frame": frame,
            "hidden": hidden,
        },
    }


def gems_jar(folder: Path, name="gems-1.0.jar") -> Path:
    """A small mod with a root, two shown advancements, a secret one and a
    recipe, plus its English names."""
    jar = folder / name
    with zipfile.ZipFile(jar, "w") as zf:
        zf.writestr(
            "fabric.mod.json",
            json.dumps({"schemaVersion": 1, "id": "gems", "name": "Gems", "version": "1.0"}),
        )
        zf.writestr(
            "assets/gems/lang/en_us.json",
            json.dumps(
                {
                    "advancements.gems.first.title": "First Gem",
                    "advancements.gems.king.title": "Gem King",
                    "advancements.gems.secret.title": "Secret",
                    "item.gems.ruby": "Ruby",
                    "item.gems.crown": "Gem Crown",
                }
            ),
        )
        zf.writestr("data/gems/advancement/root.json", json.dumps(advancement("root", None)))
        zf.writestr("data/gems/advancement/first.json", json.dumps(advancement("first")))
        zf.writestr(
            "data/gems/advancement/king.json",
            json.dumps(advancement("king", frame="challenge", icon="gems:crown")),
        )
        zf.writestr(
            "data/gems/advancement/secret.json", json.dumps(advancement("secret", hidden=True))
        )
        zf.writestr("data/gems/advancement/recipes/ruby.json", json.dumps(advancement("first")))
    return jar


def mods_dir(client) -> Path:
    return Path(core_of(client).servers["test"].mods.mods_dir)


def offered(client):
    return {s["key"]: s for s in client.get(PAGE).json()["suggested"]}


def test_a_mods_advancements_and_items_are_offered_hardest_first(agent):  # noqa: F811
    gems_jar(mods_dir(agent))
    found = agent.get(PAGE).json()["suggested"]
    assert [(s["kind"], s["goal"], s["title"]) for s in found] == [
        ("advancement", "gems:king", "Earn Gem King"),
        ("advancement", "gems:first", "Earn First Gem"),
        ("items", "gems:crown", "Get a Gem Crown"),
        ("items", "gems:ruby", "Get a Ruby"),
    ]
    king = found[0]
    assert king == {
        "key": "advancement|gems:king",
        "title": "Earn Gem King",
        "details": "Do the king thing",
        "kind": "advancement",
        "goal": "gems:king",
        "count": 1,
        "repeat": "once",
        "from": "Gems",
    }


def test_the_list_follows_the_mods_folder(agent):  # noqa: F811
    assert offered(agent) == {}
    jar = gems_jar(mods_dir(agent))
    assert "advancement|gems:first" in offered(agent)
    jar.unlink()
    assert offered(agent) == {}


def test_a_broken_jar_is_skipped(agent):  # noqa: F811
    (mods_dir(agent) / "broken.jar").write_bytes(b"not a zip")
    gems_jar(mods_dir(agent))
    assert len(offered(agent)) == 4


def test_odd_members_in_a_jar_are_skipped(agent):  # noqa: F811
    odd = gems_jar(mods_dir(agent), "odd-1.0.jar")
    with zipfile.ZipFile(odd, "a") as zf:
        zf.writestr("data/odd/advancement/deep.json", "[" * 50_000)
        locked = zipfile.ZipInfo("data/odd/advancement/locked.json")
        locked.flag_bits |= 0x1  # says it needs a password
        zf.writestr(locked, "{}")
    gems_jar(mods_dir(agent))
    page = agent.get(PAGE)
    assert page.status_code == 200, page.text
    assert "advancement|gems:king" in {s["key"] for s in page.json()["suggested"]}


def test_item_names_take_an_before_a_vowel(agent):  # noqa: F811
    jar = gems_jar(mods_dir(agent))
    with zipfile.ZipFile(jar, "a") as zf:
        zf.writestr(
            "data/gems/advancement/amber.json",
            json.dumps(advancement("amber", icon="gems:amber")),
        )
    lang = json.loads(zipfile.ZipFile(jar).read("assets/gems/lang/en_us.json"))
    lang["item.gems.amber"] = "Amber"
    lang["advancements.gems.amber.title"] = "Amber"
    rewritten = jar.with_name("gems-2.0.jar")
    with zipfile.ZipFile(jar) as old, zipfile.ZipFile(rewritten, "w") as new:
        for info in old.infolist():
            if info.filename != "assets/gems/lang/en_us.json":
                new.writestr(info, old.read(info))
        new.writestr("assets/gems/lang/en_us.json", json.dumps(lang))
    jar.unlink()
    amber = offered(agent)["items|gems:amber"]
    assert (amber["title"], amber["details"]) == ("Get an Amber", "Have one in your inventory.")


def test_add_makes_nothing_until_the_quest_is_made_then_it_goes(agent):  # noqa: F811
    gems_jar(mods_dir(agent))
    first = offered(agent)["advancement|gems:first"]
    assert agent.get(PAGE).json()["quests"] == []
    made = agent.post(
        PAGE,
        json={k: first[k] for k in ("title", "details", "kind", "goal", "count", "repeat")},
    )
    assert made.status_code == 200, made.text
    assert "advancement|gems:first" not in {s["key"] for s in made.json()["suggested"]}


def test_dismiss_hides_it_for_good(agent):  # noqa: F811
    gems_jar(mods_dir(agent))
    answer = agent.post(DISMISS, json={"key": "items|gems:ruby"})
    assert answer.status_code == 200, answer.text
    assert "items|gems:ruby" not in {s["key"] for s in answer.json()["suggested"]}
    assert "items|gems:ruby" not in offered(agent)
    assert agent.post(DISMISS, json={"key": "items|gems:ruby"}).status_code == 404
    assert agent.post(DISMISS, json={"key": "stat|nothing:here"}).status_code == 404


def test_only_manage_quests_sees_and_dismisses_them(agent):  # noqa: F811
    gems_jar(mods_dir(agent))
    owner = dict(agent.headers)
    sam = add_helper(agent, owner, servers=["test"])
    assert agent.get(PAGE, headers=sam).status_code == 403
    assert agent.post(DISMISS, json={"key": "items|gems:ruby"}, headers=sam).status_code == 403


def test_nothing_from_mods_without_stats_files(agent, monkeypatch):  # noqa: F811
    gems_jar(mods_dir(agent))
    server_type = core_of(agent).servers["test"].config.server_type
    monkeypatch.setattr(type(server_type), "stats_files", property(lambda self: False))
    monkeypatch.setattr(type(server_type), "dialect", property(lambda self: "bedrock"))
    assert offered(agent) == {}


def test_plugin_servers_get_no_mod_quests(paper):  # noqa: F811
    gems_jar(mods_dir(paper))
    assert offered(paper) == {}


def test_a_feature_adds_level_quests_only_while_on(fabric):  # noqa: F811
    assert not [k for k in offered(fabric) if k.startswith("skill|")]
    turn_on(fabric, "skills")
    level = offered(fabric)["skill|level"]
    assert (level["title"], level["count"], level["from"]) == ("Reach level 10", 10, "Skills")


def test_plugin_skills_and_jobs_each_get_one(paper):  # noqa: F811
    turn_on(paper, "skills")
    assert offered(paper)["skill|mining"]["title"] == "Reach Mining level 10"


def test_the_list_is_capped(agent, monkeypatch):  # noqa: F811
    monkeypatch.setattr(modquests, "MOST", 3)
    gems_jar(mods_dir(agent))
    assert len(offered(agent)) == 3


def test_the_route_is_in_both_route_lists():
    for app in ("desktop", "mobile"):
        routes = (ROOT / app / "api-routes.txt").read_text().splitlines()
        assert "POST /api/servers/{server_id}/quests/suggested/dismiss" in routes, app
