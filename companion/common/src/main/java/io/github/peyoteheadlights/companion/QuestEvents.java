package io.github.peyoteheadlights.companion;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

/**
 * The server log lines that tell the agent about quest moments the world
 * files don't show (see PROTOCOL.md, "Quest events"). The agent reads them
 * from the console, so a player must never be able to shape one: the
 * player is named by the id the server gives them, and names and words
 * lose their control characters, so they can't start a new line.
 */
public final class QuestEvents {
    /** Logged once at server start: boss kills come from the kill lines below. */
    public static final String ON = "Companion events: on";
    static final int MAX_NAME = 64;
    static final int MAX_WORDS = 100;
    /** Clicking an NPC again within this time logs nothing new. */
    public static final long NPC_QUIET_MILLIS = 10_000;
    /** Standing in the same structure logs it again only after this time. */
    public static final long STRUCTURE_QUIET_MILLIS = 30 * 60_000;
    private static final String ID = "[a-z0-9_.-]+:[a-z0-9_./-]+";

    private QuestEvents() {
    }

    /**
     * A player killed a mob with a custom name. null when there's nothing to
     * tell: no name, or a mob type that isn't a registry id.
     *
     * @param type the mob's registry id, like minecraft:wither_skeleton
     */
    public static String kill(UUID player, String type, String name) {
        String clean = clean(name, MAX_NAME);
        if (clean.isEmpty() || type == null || !type.matches(ID)) {
            return null;
        }
        return "Companion event: kill " + player + " " + type + " " + clean;
    }

    /** A player talked to (right-clicked) an NPC. null when the NPC has no name. */
    public static String npc(UUID player, String name) {
        String clean = clean(name, MAX_NAME);
        return clean.isEmpty() ? null : "Companion event: npc " + player + " " + clean;
    }

    /**
     * A player is inside a structure. null when the id isn't a registry id.
     *
     * @param id the structure's registry id, like minecraft:village_plains
     * @param x where the structure starts (its corner), so one structure is one place
     */
    public static String structure(UUID player, String id, int x, int z) {
        if (id == null || !id.matches(ID)) {
            return null;
        }
        return "Companion event: structure " + player + " " + id + " " + x + " " + z;
    }

    /** A player ran /quests, with any words after it. */
    public static String quests(UUID player, String words) {
        String clean = clean(words, MAX_WORDS);
        return "Companion quests: " + player + (clean.isEmpty() ? "" : " " + clean);
    }

    /** Control characters become spaces; then trimmed and cut to max characters. */
    static String clean(String text, int max) {
        if (text == null) {
            return "";
        }
        int[] kept = text.codePoints().map(c -> c < 0x20 || c == 0x7f ? ' ' : c).toArray();
        String spaced = new String(kept, 0, kept.length).strip();
        if (spaced.codePointCount(0, spaced.length()) <= max) {
            return spaced;
        }
        return spaced.substring(0, spaced.offsetByCodePoints(0, max)).strip();
    }

    /** Keeps the same line from filling the log: it goes out again only after a quiet time. */
    public static final class Quiet {
        private static final int MAX_REMEMBERED = 10_000;
        private final long quietMillis;
        /** The oldest lines are forgotten past the limit, so memory stays small. */
        private final Map<String, Long> sent = new LinkedHashMap<>() {
            @Override
            protected boolean removeEldestEntry(Map.Entry<String, Long> eldest) {
                return size() > MAX_REMEMBERED;
            }
        };

        public Quiet(long quietMillis) {
            this.quietMillis = quietMillis;
        }

        /** true when the line should be logged now. null lines never are. */
        public synchronized boolean due(String line, long nowMillis) {
            if (line == null) {
                return false;
            }
            Long at = sent.get(line);
            if (at != null && nowMillis - at < quietMillis) {
                return false;
            }
            sent.put(line, nowMillis);
            return true;
        }
    }
}
