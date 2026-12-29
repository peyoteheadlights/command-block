"""Every change to the database's tables, oldest first.

Each runs once on each install (see Database.migrate). Never change one that
has been released. Add a new one at the end instead.
"""

from __future__ import annotations

from .migrations_1_to_20 import FIRST_20

MIGRATIONS: list[tuple[int, str]] = [
    *FIRST_20,
    (
        21,
        # Join protection's name-to-address log (agent/joinguard.py): the
        # address masked (1.2.x.x), the newest few hundred per server.
        """
        CREATE TABLE join_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            name TEXT NOT NULL,
            address TEXT NOT NULL,
            result TEXT NOT NULL,
            ts REAL NOT NULL
        );
        CREATE INDEX join_log_server ON join_log(server_id, id DESC);
        """,
    ),
    (
        22,
        # Shared accounts (agent/security/records.py, agent/yourpcs.py): the
        # signed records the owner's PCs share, seq counting changes made
        # here. Each moderator gets an id that stays when their name
        # changes ("Sam 2").
        """
        CREATE TABLE sync_records (
            kind TEXT NOT NULL,
            key TEXT NOT NULL,
            body TEXT NOT NULL,
            hlc TEXT NOT NULL,
            pc TEXT NOT NULL,
            removed INTEGER NOT NULL DEFAULT 0,
            sig TEXT NOT NULL,
            seq INTEGER NOT NULL,
            PRIMARY KEY (kind, key)
        );
        CREATE INDEX sync_records_seq ON sync_records(seq);
        ALTER TABLE accounts ADD COLUMN id TEXT;
        UPDATE accounts SET id = lower(hex(randomblob(8)));
        """,
    ),
    (
        23,
        # Command buttons on the Console page (agent/api/routes/console.py),
        # and the busiest player count of each hour the agent watched a
        # server (agent/playerhours.py); an hour with no row is Unknown.
        """
        CREATE TABLE command_buttons (
            server_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            name TEXT NOT NULL,
            command TEXT NOT NULL,
            PRIMARY KEY (server_id, position)
        );
        CREATE TABLE player_hours (
            server_id TEXT NOT NULL,
            hour INTEGER NOT NULL,
            players INTEGER NOT NULL,
            PRIMARY KEY (server_id, hour)
        );
        """,
    ),
    (
        24,
        # One copy of each mod and plugin file, hard-linked into every
        # server that uses it (agent/mods/store.py). sha1 and sha512 are
        # kept so the sites can be asked by hash without reading the file.
        """
        CREATE TABLE stored_files (
            sha256 TEXT PRIMARY KEY,
            sha1 TEXT NOT NULL,
            sha512 TEXT NOT NULL,
            size INTEGER NOT NULL,
            name TEXT NOT NULL,
            first_seen REAL NOT NULL,
            locked INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX stored_files_sha1 ON stored_files(sha1);
        CREATE INDEX stored_files_sha512 ON stored_files(sha512);
        """,
    ),
    (
        25,
        # "Keep this backup": the clean-up never deletes it. What a backup
        # left out on purpose (map tiles), so a restore keeps today's copy.
        """
        ALTER TABLE backups ADD COLUMN kept INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE backups ADD COLUMN excludes TEXT;
        """,
    ),
    (
        26,
        # Where a server sits on All servers (dragged there) and the group
        # heading it's under. Empty: after the placed ones, no group.
        """
        ALTER TABLE servers ADD COLUMN position INTEGER;
        ALTER TABLE servers ADD COLUMN group_name TEXT;
        """,
    ),
    (
        27,
        # The Companion mod's last join check per player: the modpack
        # version their game said it has (empty: none) and whether it passed.
        """
        ALTER TABLE players ADD COLUMN modpack_version TEXT;
        ALTER TABLE players ADD COLUMN modpack_ok INTEGER;
        ALTER TABLE players ADD COLUMN modpack_checked REAL;
        """,
    ),
    (
        28,
        # Quest progress belongs to the Minecraft player (uuid) on the
        # quest's server; discord_id is the Discord member who joined for
        # them, if one did. A member's old row is copied to each account
        # they have linked, and to each account in its baseline, with that
        # account's own baseline number. A finished row of a member with no
        # account left is kept as "discord:<member id>" so the finish still
        # counts. A claim names the account it's for.
        """
        CREATE TABLE quest_progress_new (
            quest_id INTEGER NOT NULL,
            uuid TEXT NOT NULL,
            period TEXT NOT NULL,
            discord_id TEXT,
            baseline TEXT NOT NULL DEFAULT '{}',
            progress INTEGER NOT NULL DEFAULT 0,
            saved_at REAL,
            finished_at REAL,
            PRIMARY KEY (quest_id, uuid, period)
        );
        INSERT OR IGNORE INTO quest_progress_new
            SELECT p.quest_id, l.uuid, p.period, p.discord_id,
                CASE WHEN json_type(p.baseline, '$."' || l.uuid || '"') IS NULL THEN '{}'
                    ELSE json_object(l.uuid, json_extract(p.baseline, '$."' || l.uuid || '"'))
                END,
                p.progress, p.saved_at, p.finished_at
            FROM quest_progress p JOIN discord_links l ON l.discord_id = p.discord_id;
        INSERT OR IGNORE INTO quest_progress_new
            SELECT p.quest_id, b.key, p.period, p.discord_id, json_object(b.key, b.value),
                p.progress, p.saved_at, p.finished_at
            FROM quest_progress p, json_each(p.baseline) b;
        INSERT OR IGNORE INTO quest_progress_new
            SELECT p.quest_id, 'discord:' || p.discord_id, p.period, p.discord_id, '{}',
                p.progress, p.saved_at, p.finished_at
            FROM quest_progress p
            WHERE p.finished_at IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM quest_progress_new n WHERE n.quest_id = p.quest_id
                AND n.period = p.period AND n.discord_id = p.discord_id
            );
        DROP TABLE quest_progress;
        ALTER TABLE quest_progress_new RENAME TO quest_progress;
        CREATE INDEX quest_progress_member ON quest_progress(discord_id);
        ALTER TABLE quest_claims ADD COLUMN uuid TEXT;
        UPDATE quest_claims SET uuid = (
            SELECT l.uuid FROM discord_links l WHERE l.discord_id = quest_claims.discord_id
            ORDER BY l.linked_at LIMIT 1
        );
        """,
    ),
    (
        29,
        # A player with no Discord can finish and claim quests from chat
        # (!claim), so a reward or claim can belong to a Minecraft player
        # (uuid) with no Discord member. One reward or claim per player
        # then, as there is one per member.
        """
        CREATE TABLE quest_rewards_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quest_id INTEGER NOT NULL,
            discord_id TEXT,
            period TEXT NOT NULL,
            server_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            value TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'waiting',
            answer TEXT,
            created_at REAL NOT NULL,
            given_at REAL,
            event_id INTEGER,
            uuid TEXT,
            UNIQUE (quest_id, discord_id, period, kind)
        );
        INSERT INTO quest_rewards_new (id, quest_id, discord_id, period, server_id, kind, value,
                state, answer, created_at, given_at, event_id)
            SELECT id, quest_id, discord_id, period, server_id, kind, value, state, answer,
                created_at, given_at, event_id
            FROM quest_rewards;
        DROP TABLE quest_rewards;
        ALTER TABLE quest_rewards_new RENAME TO quest_rewards;
        CREATE UNIQUE INDEX quest_rewards_player ON quest_rewards(quest_id, uuid, period, kind)
            WHERE discord_id IS NULL;
        CREATE TABLE quest_claims_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quest_id INTEGER NOT NULL,
            discord_id TEXT,
            discord_name TEXT NOT NULL,
            period TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            screenshot TEXT,
            channel_id TEXT,
            created_at REAL NOT NULL,
            uuid TEXT,
            UNIQUE (quest_id, discord_id)
        );
        INSERT INTO quest_claims_new (id, quest_id, discord_id, discord_name, period, note,
                screenshot, channel_id, created_at, uuid)
            SELECT id, quest_id, discord_id, discord_name, period, note, screenshot, channel_id,
                created_at, uuid
            FROM quest_claims;
        DROP TABLE quest_claims;
        ALTER TABLE quest_claims_new RENAME TO quest_claims;
        CREATE UNIQUE INDEX quest_claims_player ON quest_claims(quest_id, uuid)
            WHERE discord_id IS NULL;
        """,
    ),
    (
        30,
        """
        -- Which roleplay features are turned on, per server. A feature with
        -- no row is off.
        CREATE TABLE roleplay_features (
            server_id TEXT NOT NULL,
            feature TEXT NOT NULL,
            turned_on INTEGER NOT NULL DEFAULT 0,
            changed_at REAL,
            changed_by TEXT,
            PRIMARY KEY (server_id, feature)
        );
        """,
    ),
    (
        31,
        """
        -- The Money feature's settings, per server: the owner's word for the
        -- coins, the most a player gets from rewards in a day, and whether
        -- the coin shop is open. "shown" is the name the scoreboard was last
        -- made or renamed with (NULL: not made yet).
        CREATE TABLE money_settings (
            server_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            daily_cap INTEGER NOT NULL,
            shop INTEGER NOT NULL DEFAULT 1,
            shown TEXT,
            changed_at REAL,
            changed_by TEXT
        );
        """,
    ),
    (
        32,
        """
        -- Titles, Bounties, Events and Boss events (agent/roleplay_extras.py).
        -- goal_counts: what a player did that the console shows, counted
        -- up (kind "bounty": players defeated, goal the defeated name in
        -- lower case; kind "boss": bosses defeated, goal the boss key).
        CREATE TABLE goal_counts (
            server_id TEXT NOT NULL,
            uuid TEXT NOT NULL,
            kind TEXT NOT NULL,
            goal TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (server_id, uuid, kind, goal)
        );
        -- Titles a player earned from quests: kept when Titles is off.
        CREATE TABLE titles_held (
            server_id TEXT NOT NULL,
            uuid TEXT NOT NULL,
            title TEXT NOT NULL,
            quest_id INTEGER,
            given_at REAL NOT NULL,
            PRIMARY KEY (server_id, uuid, title)
        );
        -- Entries into an entry-only event, earned from quests.
        CREATE TABLE event_entries (
            event_id INTEGER NOT NULL,
            discord_id TEXT NOT NULL,
            quest_id INTEGER,
            given_at REAL NOT NULL,
            PRIMARY KEY (event_id, discord_id)
        );
        -- A double-reward hour: quest rewards count twice until "until".
        CREATE TABLE boosts (
            server_id TEXT NOT NULL,
            uuid TEXT NOT NULL,
            until REAL NOT NULL,
            PRIMARY KEY (server_id, uuid)
        );
        -- Only players with an entry from a quest can come.
        ALTER TABLE game_events ADD COLUMN entry_only INTEGER NOT NULL DEFAULT 0;
        """,
    ),
    (
        33,
        """
        -- Races and Character cards (agent/characters.py).
        -- race_settings: the owner's races (JSON list of key, name and
        -- stats in percent) and "Name tag only". No row: the four starters.
        CREATE TABLE race_settings (
            server_id TEXT PRIMARY KEY,
            races TEXT NOT NULL,
            name_tag_only INTEGER NOT NULL DEFAULT 0,
            changed_at REAL,
            changed_by TEXT
        );
        -- A player's race. race NULL: a moderator reset it, so they can pick
        -- again. applied: the stats last set on the player (JSON, stat key
        -- -> value), so a change only sends what is different.
        CREATE TABLE race_picks (
            server_id TEXT NOT NULL,
            uuid TEXT NOT NULL,
            race TEXT,
            picked_at REAL,
            applied TEXT NOT NULL DEFAULT '{}',
            PRIMARY KEY (server_id, uuid)
        );
        CREATE TABLE character_cards (
            server_id TEXT NOT NULL,
            uuid TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            class TEXT NOT NULL DEFAULT '',
            story TEXT NOT NULL DEFAULT '',
            updated_at REAL,
            PRIMARY KEY (server_id, uuid)
        );
        """,
    ),
    (
        34,
        """
        -- Quest settings, per server. player_ideas: "Let players suggest
        -- quests" (off when there's no row).
        CREATE TABLE quest_settings (
            server_id TEXT PRIMARY KEY,
            player_ideas INTEGER NOT NULL DEFAULT 0,
            changed_at REAL,
            changed_by TEXT
        );
        """,
    ),
    (
        35,
        """
        -- Suggested quests a moderator dismissed, by "kind|goal".
        CREATE TABLE quest_dismissed (
            server_id TEXT NOT NULL,
            key TEXT NOT NULL,
            dismissed_at REAL NOT NULL,
            dismissed_by TEXT,
            PRIMARY KEY (server_id, key)
        );
        """,
    ),
    (
        36,
        """
        -- The player guide: on or off, people's text for each section
        -- (JSON {section: text}) and the sections someone has read (JSON list).
        CREATE TABLE player_guides (
            server_id TEXT PRIMARY KEY,
            turned_on INTEGER NOT NULL DEFAULT 0,
            edits TEXT NOT NULL DEFAULT '{}',
            reviewed TEXT NOT NULL DEFAULT '[]',
            changed_at REAL NOT NULL,
            changed_by TEXT
        );
        -- Which book each player got, and the newest one they were told about.
        CREATE TABLE player_guide_copies (
            server_id TEXT NOT NULL,
            uuid TEXT NOT NULL,
            version TEXT NOT NULL,
            offered TEXT NOT NULL,
            given_at REAL NOT NULL,
            PRIMARY KEY (server_id, uuid)
        );
        """,
    ),
    (
        37,
        """
        -- Quest chains: a quest opens for a player once they finished the
        -- quest it starts after. story is told to them when it opens.
        -- choice: one of a branch; a player takes only one of the quests
        -- marked choice that start after the same quest.
        ALTER TABLE quests ADD COLUMN after_id INTEGER;
        ALTER TABLE quests ADD COLUMN story TEXT NOT NULL DEFAULT '';
        ALTER TABLE quests ADD COLUMN choice INTEGER NOT NULL DEFAULT 0;
        """,
    ),
    (
        38,
        """
        -- Server goal: every player online counts toward one total, and
        -- everyone who helped gets the rewards when the total is reached.
        ALTER TABLE quests ADD COLUMN shared INTEGER NOT NULL DEFAULT 0;
        """,
    ),
    (
        39,
        """
        -- Leaderboards: the board settings of each server, and its seasons.
        -- start: each board's numbers when the season started, as JSON
        -- {board: {uuid: number}}; a board shows what was done since.
        -- winners: the top players when the season ended, as JSON.
        CREATE TABLE board_settings (
            server_id TEXT PRIMARY KEY,
            names INTEGER NOT NULL DEFAULT 1,
            sidebar TEXT NOT NULL DEFAULT '',
            seasons TEXT NOT NULL DEFAULT 'manual',
            changed_at REAL,
            changed_by TEXT
        );
        CREATE TABLE board_seasons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            number INTEGER NOT NULL,
            started_at REAL NOT NULL,
            ended_at REAL,
            start TEXT NOT NULL DEFAULT '{}',
            winners TEXT NOT NULL DEFAULT '[]'
        );
        CREATE INDEX board_seasons_server ON board_seasons (server_id, number);
        """,
    ),
    (
        40,
        """
        -- How serious each phone alert is (info, success, warn or error),
        -- so the Notifications tab colours it like the desktop's feed.
        ALTER TABLE app_alerts ADD COLUMN level TEXT NOT NULL DEFAULT 'info';
        """,
    ),
]
