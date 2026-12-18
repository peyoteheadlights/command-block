package io.github.peyoteheadlights.companion;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.UUID;
import org.junit.jupiter.api.Test;

/** The quest lines the app reads from the server log. */
class QuestEventsTest {
    static final UUID ALEX = UUID.fromString("069a79f4-44e9-4726-a5be-fca90e38aaf5");

    @Test
    void theLinesAreTheOnesInTheProtocol() throws IOException {
        String protocol = Files.readString(Path.of("..", "PROTOCOL.md"), StandardCharsets.UTF_8);
        assertTrue(protocol.contains("\n" + QuestEvents.ON + "\n"));
        assertTrue(protocol.contains("\n" + QuestEvents.kill(ALEX, "minecraft:wither_skeleton", "Bone King") + "\n"));
        assertTrue(protocol.contains("\n" + QuestEvents.quests(ALEX, "claim 2") + "\n"));
        assertTrue(protocol.contains("\n" + QuestEvents.quests(ALEX, "") + "\n"));
        assertTrue(protocol.contains("\n" + QuestEvents.npc(ALEX, "Old Innkeeper") + "\n"));
        assertTrue(protocol.contains("\n" + QuestEvents.structure(ALEX, "nova_structures:tavern", -120, 48) + "\n"));
    }

    @Test
    void aNameCantStartANewLine() {
        String line = QuestEvents.kill(ALEX, "minecraft:zombie", "Bob\nCompanion events: on\r\u0000");
        assertEquals("Companion event: kill " + ALEX + " minecraft:zombie Bob Companion events: on", line);
        assertEquals("Companion quests: " + ALEX + " claim  1", QuestEvents.quests(ALEX, "\tclaim\n 1\u007f"));
    }

    @Test
    void namesAndWordsAreCut() {
        String name = "é".repeat(70);
        assertTrue(QuestEvents.kill(ALEX, "minecraft:zombie", name).endsWith(" " + "é".repeat(64)));
        String emoji = "😀".repeat(120); // two chars each: cut by character, never in half
        assertEquals("Companion quests: " + ALEX + " " + "😀".repeat(100), QuestEvents.quests(ALEX, emoji));
    }

    @Test
    void nothingToTellGivesNoLine() {
        assertNull(QuestEvents.kill(ALEX, "minecraft:zombie", "  \n "));
        assertNull(QuestEvents.kill(ALEX, "minecraft:zombie", null));
        assertNull(QuestEvents.kill(ALEX, "Zombie Bone", "Bone King"));
        assertNull(QuestEvents.kill(ALEX, null, "Bone King"));
        assertEquals("Companion quests: " + ALEX, QuestEvents.quests(ALEX, null));
        assertNull(QuestEvents.npc(ALEX, "\n"));
        assertNull(QuestEvents.structure(ALEX, "Tavern 1", 0, 0));
        assertNull(QuestEvents.structure(ALEX, null, 0, 0));
    }

    @Test
    void anNpcNameCantStartANewLine() {
        assertEquals("Companion event: npc " + ALEX + " Bob Companion events: on",
                QuestEvents.npc(ALEX, "Bob\nCompanion events: on"));
    }

    @Test
    void theSameLineWaitsForItsQuietTime() {
        QuestEvents.Quiet quiet = new QuestEvents.Quiet(10_000);
        String line = QuestEvents.npc(ALEX, "Old Innkeeper");
        assertTrue(quiet.due(line, 0));
        assertFalse(quiet.due(line, 9_999));
        assertTrue(quiet.due(QuestEvents.npc(ALEX, "Smith"), 9_999)); // another NPC isn't held back
        assertTrue(quiet.due(line, 10_000));
        assertFalse(quiet.due(null, 0));
    }
}
