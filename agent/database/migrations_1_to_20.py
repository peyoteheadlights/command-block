"""The database changes numbered 1 to 20. See migrations.py."""

from __future__ import annotations

FIRST_20: list[tuple[int, str]] = [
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
]
