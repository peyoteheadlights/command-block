package io.github.peyoteheadlights.companion;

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
        if (clean.isEmpty() || type == null || !type.matches("[a-z0-9_.-]+:[a-z0-9_./-]+")) {
            return null;
        }
        return "Companion event: kill " + player + " " + type + " " + clean;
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
}
