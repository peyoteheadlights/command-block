"""SQLite storage with a tiny forward-only migration runner.

Raw Minecraft logs stay on disk as files; only metadata, pointers and small
structured rows live here.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ..events import AGENT_SCOPE

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE servers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            directory TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE TABLE events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            ts REAL NOT NULL,
            type TEXT NOT NULL,
            level TEXT NOT NULL DEFAULT 'info',
            message TEXT NOT NULL,
            data TEXT
        );
        CREATE INDEX idx_events_ts ON events(server_id, ts DESC);
        CREATE TABLE players (
            server_id TEXT NOT NULL,
            username TEXT NOT NULL,
            uuid TEXT,
            first_seen REAL,
            last_seen REAL,
            total_seconds REAL NOT NULL DEFAULT 0,
            sessions INTEGER NOT NULL DEFAULT 0,
            online INTEGER NOT NULL DEFAULT 0,
            session_started REAL,
            PRIMARY KEY (server_id, username)
        );
        CREATE TABLE player_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            username TEXT NOT NULL,
            uuid TEXT,
            joined_at REAL NOT NULL,
            left_at REAL
        );
        CREATE TABLE metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            ts REAL NOT NULL,
            cpu_percent REAL,
            ram_used_mb REAL,
            ram_total_mb REAL,
            proc_ram_mb REAL,
            disk_free_gb REAL,
            disk_percent REAL,
            net_sent_mb REAL,
            net_recv_mb REAL,
            tps REAL,
            mspt REAL,
            players INTEGER
        );
        CREATE INDEX idx_metrics_ts ON metrics(server_id, ts DESC);
        CREATE TABLE crashes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            ts REAL NOT NULL,
            exit_code INTEGER,
            category TEXT,
            confidence TEXT,
            summary TEXT,
            evidence TEXT,
            report_path TEXT,
            log_path TEXT,
            context TEXT,
            restarted INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE backups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            name TEXT NOT NULL,
            path TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'manual',
            created_at REAL NOT NULL,
            size_bytes INTEGER NOT NULL DEFAULT 0,
            includes TEXT,
            sha256 TEXT,
            status TEXT NOT NULL DEFAULT 'ok',
            note TEXT
        );
        CREATE TABLE mod_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            ts REAL NOT NULL,
            user TEXT,
            action TEXT NOT NULL,
            mod_id TEXT,
            mod_name TEXT,
            old_version TEXT,
            new_version TEXT,
            source TEXT,
            sha256 TEXT,
            result TEXT NOT NULL DEFAULT 'ok',
            detail TEXT
        );
        CREATE TABLE mod_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            mod_id TEXT NOT NULL,
            version TEXT NOT NULL,
            filename TEXT NOT NULL,
            archive_path TEXT NOT NULL,
            sha256 TEXT,
            source TEXT,
            created_at REAL NOT NULL
        );
        CREATE TABLE schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            name TEXT NOT NULL,
            task TEXT NOT NULL,
            kind TEXT NOT NULL,
            expr TEXT NOT NULL,
            payload TEXT,
            enabled INTEGER NOT NULL DEFAULT 1,
            last_run REAL,
            next_run REAL,
            last_result TEXT
        );
        CREATE TABLE audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            user TEXT,
            source_ip TEXT,
            action TEXT NOT NULL,
            target TEXT,
            result TEXT NOT NULL DEFAULT 'ok',
            detail TEXT
        );
        CREATE TABLE notifications_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            channel TEXT NOT NULL,
            event TEXT NOT NULL,
            status TEXT NOT NULL,
            detail TEXT
        );
        CREATE TABLE sessions (
            token_hash TEXT PRIMARY KEY,
            user TEXT NOT NULL,
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL,
            last_used REAL,
            source_ip TEXT,
            label TEXT
        );
        CREATE TABLE login_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            user TEXT,
            source_ip TEXT,
            success INTEGER NOT NULL
        );
        """,
    ),
    (
        2,
        """
        CREATE TABLE settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at REAL NOT NULL
        );
        """,
    ),
    (
        3,
        # Several servers. Settings rows written by one server's managers
        # are now keyed "server:<id>:<key>"; an install with exactly one
        # registered server gets its existing rows copied to that form (the
        # originals are left as they were). Audit entries can name the server
        # they were about. Jobs are long operations the apps follow.
        """
        INSERT OR IGNORE INTO settings (key, value, updated_at)
        SELECT 'server:' || s.id || ':' || st.key, st.value, st.updated_at
        FROM settings st, servers s
        WHERE (SELECT COUNT(*) FROM servers) = 1 AND st.key NOT LIKE 'server:%';
        ALTER TABLE audit_log ADD COLUMN server_id TEXT;
        CREATE TABLE jobs (
            id TEXT PRIMARY KEY,
            server_id TEXT,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            state TEXT NOT NULL,
            risky INTEGER NOT NULL DEFAULT 0,
            done REAL,
            total REAL,
            unit TEXT,
            step TEXT,
            message TEXT,
            result TEXT,
            user TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            finished_at REAL
        );
        CREATE INDEX idx_jobs_created ON jobs(created_at DESC);
        """,
    ),
    (
        4,
        # Each server's color, so it follows the server to every device.
        # Empty until the agent assigns the next unused palette color.
        """
        ALTER TABLE servers ADD COLUMN color TEXT;
        """,
    ),
    (
        5,
        # Server types. Every server registered before them is Fabric. The
        # loader column records the loader version this app installed
        # (empty when the app did not install it); what is actually running
        # is only ever read from the console.
        """
        ALTER TABLE servers ADD COLUMN type TEXT NOT NULL DEFAULT 'fabric';
        ALTER TABLE servers ADD COLUMN loader TEXT;
        """,
    ),
    (
        6,
        # Which edition a player joined from. Empty for everyone seen before
        # crossplay existed: that is Unknown, not Java.
        """
        ALTER TABLE players ADD COLUMN edition TEXT;
        """,
    ),
    (
        7,
        # Phone alerts: one row per browser that subscribed to Web Push.
        # The endpoint is the push service's own address for that browser,
        # and the two keys are the ones it handed over to be written to.
        """
        CREATE TABLE push_subscriptions (
            endpoint TEXT PRIMARY KEY,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            user TEXT,
            label TEXT,
            created_at REAL NOT NULL,
            last_sent REAL,
            last_result TEXT
        );
        """,
    ),
    (
        8,
        # Helper accounts: friends' own logins with limited access. The
        # password is hashed exactly like the owner's; servers is a JSON list
        # of the server ids the helper may use, empty for every server.
        # Each backup can also have a second copy off the PC (another drive
        # or a synced cloud folder), with that copy's own checked status.
        """
        CREATE TABLE accounts (
            username TEXT PRIMARY KEY COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'helper',
            servers TEXT,
            created_at REAL NOT NULL,
            created_by TEXT,
            password_changed_at REAL
        );
        ALTER TABLE backups ADD COLUMN copy_path TEXT;
        ALTER TABLE backups ADD COLUMN copy_status TEXT;
        ALTER TABLE backups ADD COLUMN copy_detail TEXT;
        ALTER TABLE backups ADD COLUMN copy_checked_at REAL;
        """,
    ),
    (
        9,
        # "Keep me signed in on this device": a longer sign-in that each use
        # renews, listed with the others on the Security page.
        """
        ALTER TABLE sessions ADD COLUMN remember INTEGER NOT NULL DEFAULT 0;
        """,
    ),
    (
        10,
        # Alerts the phone app's Notifications tab reads from the agent,
        # since the app has no Google or Apple push. Only the newest few
        # hundred are kept.
        """
        CREATE TABLE app_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            server_id TEXT,
            event TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            page TEXT NOT NULL,
            url TEXT NOT NULL
        );
        """,
    ),
    (
        11,
        # Phones the app registered for lock-screen alerts through Google's
        # push service (agent/notifications/fcm.py). Each belongs to one
        # sign-in and goes when that sign-in ends.
        """
        CREATE TABLE app_phones (
            token TEXT PRIMARY KEY,
            session TEXT NOT NULL REFERENCES sessions(token_hash) ON DELETE CASCADE,
            user TEXT NOT NULL,
            platform TEXT NOT NULL,
            label TEXT,
            created_at REAL NOT NULL,
            last_sent REAL,
            last_result TEXT
        );
        CREATE INDEX app_phones_session ON app_phones(session);
        """,
    ),
    (
        12,
        # Undo and Redo: each server's two stacks of changes (agent/changes.py).
        # scope is a JSON list of what Undo puts back, NULL for everything the
        # backup holds.
        """
        CREATE TABLE changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            job_id TEXT,
            title TEXT NOT NULL,
            user TEXT,
            scope TEXT,
            before_backup_id INTEGER NOT NULL,
            after_backup_id INTEGER,
            undone INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL,
            moved_at REAL,
            moved_by TEXT
        );
        CREATE INDEX changes_server ON changes(server_id, undone, id);
        """,
    ),
    (
        13,
        # A phone app's sign-in lasts until it is signed out: the person
        # scans the code and signs in once, and time alone never asks them
        # again.
        """
        ALTER TABLE sessions ADD COLUMN until_signed_out INTEGER NOT NULL DEFAULT 0;
        """,
    ),
    (
        14,
        # Moderators' permissions per server. grants is a JSON object of
        # server id to the permissions ticked there;
        # new_server_grants is what an "All servers" moderator gets on the
        # servers grants doesn't name. Helpers from before get what helpers
        # could do then ("Look after it") on the servers they had. An invite
        # lets a new moderator choose their password; only its hash is kept.
        """
        ALTER TABLE accounts ADD COLUMN grants TEXT;
        ALTER TABLE accounts ADD COLUMN new_server_grants TEXT;
        UPDATE accounts SET new_server_grants = '["backups.create", "chat.send",
            "console.read", "players.manage", "server.control", "server.view"]';
        UPDATE accounts SET grants = CASE WHEN servers IS NULL THEN '{}' ELSE (
            SELECT json_group_object(value, json(accounts.new_server_grants))
            FROM json_each(accounts.servers)
        ) END;
        CREATE TABLE invites (
            token_hash TEXT PRIMARY KEY,
            username TEXT NOT NULL COLLATE NOCASE,
            created_at REAL NOT NULL,
            created_by TEXT,
            expires_at REAL NOT NULL,
            used_at REAL,
            cancelled_at REAL
        );
        CREATE INDEX invites_user ON invites(username);
        """,
    ),
    (
        15,
        # Alerts: the events a sign-in chose for its own device (a
        # JSON list), NULL when it follows the shared list. wake_key_hash:
        # the hash of that device's wake key (agent/wake.py). pc_grants: a
        # moderator's PC-wide permissions (a JSON list), such as "Start the
        # agent".
        """
        ALTER TABLE sessions ADD COLUMN alerts TEXT;
        ALTER TABLE sessions ADD COLUMN wake_key_hash TEXT;
        ALTER TABLE accounts ADD COLUMN pc_grants TEXT;
        """,
    ),
    (
        16,
        # The Discord bot (agent/discord). discord_channels: the channels
        # it uses in each Discord server, server_id '' for one shared by
        # every Minecraft server (alerts) and for the category.
        # discord_roles: the Discord roles it made and hands out.
        # discord_role_grants: what a Discord role may do on a server (a
        # JSON list, like a moderator's grants). discord_links: Linked
        # accounts, one Discord member per Minecraft account (its uuid, or
        # a Bedrock player's xuid). discord_link_requests: Bedrock players
        # waiting for the owner or a moderator to approve their link.
        """
        CREATE TABLE discord_channels (
            guild_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            server_id TEXT NOT NULL DEFAULT '',
            channel_id TEXT NOT NULL,
            PRIMARY KEY (guild_id, kind, server_id)
        );
        CREATE TABLE discord_roles (
            guild_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            role_id TEXT NOT NULL,
            PRIMARY KEY (guild_id, kind)
        );
        CREATE TABLE discord_role_grants (
            guild_id TEXT NOT NULL,
            role_id TEXT NOT NULL,
            server_id TEXT NOT NULL,
            role_name TEXT NOT NULL DEFAULT '',
            permissions TEXT NOT NULL,
            PRIMARY KEY (guild_id, role_id, server_id)
        );
        CREATE TABLE discord_links (
            uuid TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            edition TEXT,
            server_id TEXT NOT NULL,
            discord_id TEXT NOT NULL,
            discord_name TEXT NOT NULL,
            linked_at REAL NOT NULL,
            linked_by TEXT
        );
        CREATE INDEX discord_links_member ON discord_links(discord_id);
        CREATE TABLE discord_link_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            name TEXT NOT NULL,
            discord_id TEXT NOT NULL,
            discord_name TEXT NOT NULL,
            channel_id TEXT,
            created_at REAL NOT NULL,
            UNIQUE (server_id, discord_id)
        );
        """,
    ),
    (
        17,
        # Levels (agent/levels.py): the XP a Discord member got for an
        # event attended or a quest finished, once per (source, ref).
        # Playtime XP isn't kept here: it's worked out from players.
        """
        CREATE TABLE level_xp (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            discord_id TEXT NOT NULL,
            source TEXT NOT NULL,
            ref TEXT NOT NULL,
            amount INTEGER NOT NULL,
            at REAL NOT NULL,
            UNIQUE (discord_id, source, ref)
        );
        """,
    ),
    (
        18,
        # Quests (agent/quests.py). quests: what to do and the rewards (a
        # JSON list of reward templates, never a command). quest_progress:
        # a member's progress in one period ('once', a day, a Monday, a
        # month or a year), counted from the numbers when it began
        # (baseline, account id -> number). quest_claims: "done" claims
        # waiting for approval. quest_suggestions: /quest suggest.
        # quest_rewards: each reward owed, until it's given.
        """
        CREATE TABLE quests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            title TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL,
            goal TEXT NOT NULL DEFAULT '',
            count INTEGER NOT NULL DEFAULT 1,
            repeat TEXT NOT NULL DEFAULT 'once',
            ends_at REAL,
            rewards TEXT NOT NULL DEFAULT '[]',
            created_at REAL NOT NULL,
            created_by TEXT NOT NULL,
            ended_at REAL
        );
        CREATE TABLE quest_progress (
            quest_id INTEGER NOT NULL,
            discord_id TEXT NOT NULL,
            period TEXT NOT NULL,
            baseline TEXT NOT NULL DEFAULT '{}',
            progress INTEGER NOT NULL DEFAULT 0,
            saved_at REAL,
            finished_at REAL,
            PRIMARY KEY (quest_id, discord_id, period)
        );
        CREATE TABLE quest_claims (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quest_id INTEGER NOT NULL,
            discord_id TEXT NOT NULL,
            discord_name TEXT NOT NULL,
            period TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            screenshot TEXT,
            channel_id TEXT,
            created_at REAL NOT NULL,
            UNIQUE (quest_id, discord_id)
        );
        CREATE TABLE quest_suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            discord_id TEXT NOT NULL,
            discord_name TEXT NOT NULL,
            title TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '',
            channel_id TEXT,
            created_at REAL NOT NULL
        );
        CREATE TABLE quest_rewards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quest_id INTEGER NOT NULL,
            discord_id TEXT NOT NULL,
            period TEXT NOT NULL,
            server_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            value TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'waiting',
            answer TEXT,
            created_at REAL NOT NULL,
            given_at REAL,
            UNIQUE (quest_id, discord_id, period, kind)
        );
        """,
    ),
    (
        19,
        # Events and polls (agent/game_events.py). game_events: our own
        # events ("events" is the Activity table), with each step's time
        # (started, saved, counted, approved) so it happens once. posts:
        # the bot's messages, channel id -> {"message", "words"}.
        # event_rsvps: Going / Maybe / Can't. event_attendance: who came,
        # how it was decided (measured, suggested, fixed). Event rewards
        # go in quest_rewards with quest_id 0, period "event:<id>" and
        # event_id. polls and poll_votes: one vote per member.
        """
        CREATE TABLE game_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            title TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL,
            goal TEXT NOT NULL DEFAULT '',
            starts_at REAL NOT NULL,
            ends_at REAL NOT NULL,
            start_server INTEGER NOT NULL DEFAULT 0,
            rewards TEXT NOT NULL DEFAULT '[]',
            created_at REAL NOT NULL,
            created_by TEXT NOT NULL,
            cancelled_at REAL,
            reminded_at REAL,
            started_at REAL,
            counted_at REAL,
            approved_at REAL,
            posts TEXT NOT NULL DEFAULT '{}'
        );
        CREATE TABLE event_rsvps (
            event_id INTEGER NOT NULL,
            discord_id TEXT NOT NULL,
            discord_name TEXT NOT NULL,
            answer TEXT NOT NULL,
            at REAL NOT NULL,
            PRIMARY KEY (event_id, discord_id)
        );
        CREATE TABLE event_attendance (
            event_id INTEGER NOT NULL,
            discord_id TEXT NOT NULL,
            discord_name TEXT NOT NULL,
            minutes INTEGER NOT NULL DEFAULT 0,
            attended INTEGER NOT NULL DEFAULT 0,
            how TEXT NOT NULL,
            fixed_by TEXT,
            fixed_at REAL,
            PRIMARY KEY (event_id, discord_id)
        );
        CREATE TABLE polls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            question TEXT NOT NULL,
            answers TEXT NOT NULL,
            closes_at REAL NOT NULL,
            created_at REAL NOT NULL,
            created_by TEXT NOT NULL,
            closed_at REAL,
            posts TEXT NOT NULL DEFAULT '{}'
        );
        CREATE TABLE poll_votes (
            poll_id INTEGER NOT NULL,
            discord_id TEXT NOT NULL,
            answer INTEGER NOT NULL,
            at REAL NOT NULL,
            PRIMARY KEY (poll_id, discord_id)
        );
        ALTER TABLE quest_rewards ADD COLUMN event_id INTEGER;
        """,
    ),
    (
        20,
        # agent/whitelist.py and /report. whitelist_forms: requests to join
        # (/whitelist ask), one open per member per server. ip_addresses:
        # an address an IP whitelist add-on turned a player away from,
        # encrypted (address), masked for showing, digest (a keyed hash) to
        # find it again; state new, allowed or ignored. discord_reports:
        # /report's private threads, for the "See the report" button.
        """
        CREATE TABLE whitelist_forms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            name TEXT NOT NULL,
            why TEXT NOT NULL,
            discord_id TEXT NOT NULL,
            discord_name TEXT NOT NULL,
            channel_id TEXT,
            created_at REAL NOT NULL,
            UNIQUE (server_id, discord_id)
        );
        CREATE TABLE ip_addresses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            name TEXT NOT NULL,
            address TEXT NOT NULL,
            masked TEXT NOT NULL,
            digest TEXT NOT NULL,
            why TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'new',
            seen_at REAL NOT NULL,
            answered_by TEXT,
            answered_at REAL,
            UNIQUE (server_id, digest)
        );
        CREATE TABLE discord_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id TEXT NOT NULL,
            guild_id TEXT NOT NULL,
            thread_id TEXT NOT NULL,
            reporter_id TEXT NOT NULL,
            player TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        """,
    ),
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


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self.migrate()

    # -- core -------------------------------------------------------------
    def migrate(self) -> int:
        """Apply pending migrations, each in its own transaction.

        A migration and its schema_version row commit together or not at
        all, so a failure never leaves a half-applied schema behind.
        """
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)"
            )
            self._conn.commit()
            row = self._conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
            current = row["v"] or 0
            for version, script in MIGRATIONS:
                if version <= current:
                    continue
                # executescript commits anything pending and then runs the
                # script as-is, so the transaction is opened and closed
                # inside the script itself.
                try:
                    self._conn.executescript(
                        "BEGIN;\n"
                        f"{script}\n;"
                        "INSERT INTO schema_version (version, applied_at) "
                        f"VALUES ({int(version)}, {time.time()!r});\n"
                        "COMMIT;"
                    )
                except sqlite3.Error:
                    self._conn.rollback()
                    raise
                current = version
            return current

    @property
    def version(self) -> int:
        row = self._conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
        return row["v"] or 0

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, tuple(params))
            self._conn.commit()
            return cur

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def insert(self, table: str, values: dict[str, Any]) -> int:
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        cur = self.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", list(values.values()))
        return int(cur.lastrowid or 0)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- helpers ----------------------------------------------------------
    def register_server(
        self, server_id: str, name: str, directory: str, type_: str = "fabric"
    ) -> None:
        self.execute(
            "INSERT INTO servers (id, name, directory, created_at, type) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, directory=excluded.directory, "
            "type=excluded.type",
            (server_id, name, directory, time.time(), type_),
        )

    def set_server_software(self, server_id: str, type_: str, loader: str | None) -> None:
        """Record the type and the loader version this app installed."""
        self.execute(
            "UPDATE servers SET type = ?, loader = ? WHERE id = ?", (type_, loader, server_id)
        )

    def server_row(self, server_id: str) -> dict | None:
        return self.query_one("SELECT * FROM servers WHERE id = ?", (server_id,))

    def server_color(self, server_id: str) -> str | None:
        row = self.query_one("SELECT color FROM servers WHERE id = ?", (server_id,))
        return row["color"] if row else None

    def set_server_color(self, server_id: str, color: str) -> None:
        self.execute("UPDATE servers SET color = ? WHERE id = ?", (color, server_id))

    def set_server_order(self, server_ids: list[str]) -> None:
        """The list order on All servers, first to last."""
        with self._lock, self._conn:
            for position, server_id in enumerate(server_ids):
                self._conn.execute(
                    "UPDATE servers SET position = ? WHERE id = ?", (position, server_id)
                )

    def set_server_group(self, server_id: str, group: str | None) -> None:
        self.execute("UPDATE servers SET group_name = ? WHERE id = ?", (group or None, server_id))

    def add_event(
        self,
        server_id: str,
        type_: str,
        message: str,
        level: str = "info",
        data: dict | None = None,
    ) -> int:
        return self.insert(
            "events",
            {
                "server_id": server_id,
                "ts": time.time(),
                "type": type_,
                "level": level,
                "message": message,
                "data": json.dumps(data) if data else None,
            },
        )

    def add_events(self, rows: list[dict[str, Any]]) -> None:
        """Insert many event rows in one transaction."""
        if not rows:
            return
        with self._lock:
            self._conn.executemany(
                "INSERT INTO events (server_id, ts, type, level, message, data) "
                "VALUES (:server_id, :ts, :type, :level, :message, :data)",
                rows,
            )
            self._conn.commit()

    def command_buttons(self, server_id: str) -> list[dict]:
        return self.query(
            "SELECT name, command FROM command_buttons WHERE server_id = ? ORDER BY position",
            (server_id,),
        )

    def set_command_buttons(self, server_id: str, buttons: list[tuple[str, str]]) -> None:
        """Replace a server's command buttons (name, command), in one transaction."""
        with self._lock:
            self._conn.execute("DELETE FROM command_buttons WHERE server_id = ?", (server_id,))
            self._conn.executemany(
                "INSERT INTO command_buttons (server_id, position, name, command) "
                "VALUES (?, ?, ?, ?)",
                [(server_id, i, name, command) for i, (name, command) in enumerate(buttons)],
            )
            self._conn.commit()

    def recent_events(self, server_id: str, limit: int = 100) -> list[dict]:
        """One server's events, plus the agent-wide ones (sign-ins, the
        agent starting), which belong on every server's history."""
        return self.query(
            "SELECT * FROM events WHERE server_id IN (?, ?) ORDER BY ts DESC LIMIT ?",
            (server_id, AGENT_SCOPE, limit),
        )

    def list_servers(self) -> list[dict]:
        return self.query("SELECT * FROM servers")

    def audit_entries(self, limit: int = 100) -> list[dict]:
        return self.query("SELECT * FROM audit_log ORDER BY ts DESC LIMIT ?", (limit,))

    def audit(
        self,
        action: str,
        user: str | None = None,
        target: str | None = None,
        result: str = "ok",
        detail: str | None = None,
        source_ip: str | None = None,
        server_id: str | None = None,
    ) -> int:
        return self.insert(
            "audit_log",
            {
                "ts": time.time(),
                "user": user,
                "source_ip": source_ip,
                "action": action,
                "target": target,
                "result": result,
                "detail": detail,
                "server_id": server_id,
            },
        )

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.query_one("SELECT value FROM settings WHERE key = ?", (key,))
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return row["value"]

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, json.dumps(value), time.time()),
        )

    def prune(self, metrics_days: int = 14, events_keep: int = 5000) -> None:
        cutoff = time.time() - metrics_days * 86400
        self.execute("DELETE FROM metrics WHERE ts < ?", (cutoff,))
        self.execute(
            "DELETE FROM player_hours WHERE hour < ?", (int(time.time() // 3600) - 28 * 24,)
        )
        self.execute(
            "DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT ?)",
            (events_keep,),
        )
        self.execute("DELETE FROM login_attempts WHERE ts < ?", (time.time() - 30 * 86400,))


class ServerDb:
    """One server's handle on the shared database.

    Settings rows are kept apart per server ("server:<id>:<key>"), and audit
    entries record the server. Everything else is the shared Database; the
    queries themselves already filter on server_id.
    """

    def __init__(self, db: Database, server_id: str):
        self.db = db
        self.server_id = server_id

    def __getattr__(self, name: str) -> Any:
        return getattr(self.db, name)

    def _key(self, key: str) -> str:
        return f"server:{self.server_id}:{key}"

    def get_setting(self, key: str, default: Any = None) -> Any:
        return self.db.get_setting(self._key(key), default)

    def set_setting(self, key: str, value: Any) -> None:
        self.db.set_setting(self._key(key), value)

    def audit(self, action: str, **kwargs: Any) -> int:
        kwargs.setdefault("server_id", self.server_id)
        return self.db.audit(action, **kwargs)
