package io.github.peyoteheadlights.companion;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.function.Consumer;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

/** The Bedrock quest menu, shown through stand-ins shaped like Floodgate's and Cumulus's API. */
class BedrockMenuTest {
    static final UUID STEVE = BedrockTest.STEVE;
    static final UUID ALEX = QuestEventsTest.ALEX;
    static final String MENU = "{\"title\":\"Quests\",\"text\":\"Pick one\",\"buttons\":["
            + "{\"text\":\"1. Bring diamonds (not joined)\",\"words\":\"claim 1\"},"
            + "{\"text\":\"Suggest a quest\",\"words\":\"suggest\",\"ask\":\"Your quest idea\"}]}";
    static final List<Form> SHOWN = new ArrayList<>();
    static boolean floodgateUp;

    /** One form as Floodgate got it: its title, text, buttons and what pressing them does. */
    public static final class Form implements SimpleBuilder, CustomBuilder {
        UUID player;
        String title;
        String text;
        String input;
        final List<String> buttons = new ArrayList<>();
        final List<Consumer<Object>> clicks = new ArrayList<>();
        Consumer<Object> done;

        @Override
        public Form title(String title) {
            this.title = title;
            return this;
        }

        @Override
        public Form validResultHandler(Consumer<Object> handler) {
            done = handler;
            return this;
        }

        @Override
        public Form content(String content) {
            text = content;
            return this;
        }

        @Override
        public Form button(String text, Consumer<Object> callback) {
            buttons.add(text);
            clicks.add(callback);
            return this;
        }

        @Override
        public Form input(String text, String placeholder) {
            input = text;
            return this;
        }
    }

    public interface Builder {
        Builder title(String title);

        Builder validResultHandler(Consumer<Object> handler);
    }

    public interface SimpleBuilder extends Builder {
        SimpleBuilder content(String content);

        SimpleBuilder button(String text, Consumer<Object> callback);
    }

    public interface CustomBuilder extends Builder {
        CustomBuilder input(String text, String placeholder);
    }

    public static final class Simple {
        public static SimpleBuilder builder() {
            return new Form();
        }
    }

    public static final class Custom {
        public static CustomBuilder builder() {
            return new Form();
        }
    }

    /** What a player typed into an input form. */
    public record Typed(String text) {
        public String asInput(int index) {
            return index == 0 ? text : null;
        }
    }

    public static final class Api {
        public static Api getInstance() {
            return floodgateUp ? new Api() : null;
        }

        public boolean isFloodgatePlayer(UUID id) {
            return STEVE.equals(id);
        }

        public boolean sendForm(UUID player, Builder form) {
            if (!isFloodgatePlayer(player)) {
                return false;
            }
            ((Form) form).player = player;
            SHOWN.add((Form) form);
            return true;
        }
    }

    final List<String> logged = new ArrayList<>();
    final BedrockMenu menu = new BedrockMenu(Map.of(
            "api", Api.class.getName(),
            "simple", Simple.class.getName(),
            "simpleBuilder", SimpleBuilder.class.getName(),
            "custom", Custom.class.getName(),
            "customBuilder", CustomBuilder.class.getName(),
            "builder", Builder.class.getName(),
            "customResponse", Typed.class.getName()));

    @BeforeEach
    void reset() {
        SHOWN.clear();
        floodgateUp = true;
    }

    static String command(UUID player, String json) {
        return player + " " + Base64.getEncoder().encodeToString(json.getBytes(StandardCharsets.UTF_8));
    }

    @Test
    void aBedrockPlayerSeesTheMenu() throws BadInput {
        assertTrue(menu.show(command(STEVE, MENU), logged::add));
        Form form = SHOWN.get(0);
        assertEquals(STEVE, form.player);
        assertEquals("Quests", form.title);
        assertEquals("Pick one", form.text);
        assertEquals(List.of("1. Bring diamonds (not joined)", "Suggest a quest"), form.buttons);
    }

    @Test
    void aButtonLogsTheSameLineAsTypingIt() throws BadInput {
        menu.show(command(STEVE, MENU), logged::add);
        SHOWN.get(0).clicks.get(0).accept(null);
        assertEquals(List.of(QuestEvents.quests(STEVE, "claim 1")), logged);
    }

    @Test
    void anAskButtonSendsWhatThePlayerTyped() throws BadInput {
        menu.show(command(STEVE, MENU), logged::add);
        SHOWN.get(0).clicks.get(1).accept(null);
        Form ask = SHOWN.get(1);
        assertEquals("Suggest a quest", ask.title);
        assertEquals("Your quest idea", ask.input);
        ask.done.accept(new Typed("   "));
        assertEquals(List.of(), logged, "nothing typed: nothing sent");
        ask.done.accept(new Typed("Build a\nlighthouse"));
        assertEquals(List.of(QuestEvents.quests(STEVE, "suggest Build a lighthouse")), logged);
    }

    @Test
    void javaPlayersAndNoFloodgateGetTheChatListInstead() throws BadInput {
        assertFalse(menu.show(command(ALEX, MENU), logged::add));
        floodgateUp = false;
        assertFalse(menu.show(command(STEVE, MENU), logged::add));
        assertFalse(new BedrockMenu(Map.of("api", "org.example.NotThere", "simple", "org.example.NotThere",
                "simpleBuilder", "x", "builder", "x")).show(command(STEVE, MENU), logged::add));
        assertTrue(SHOWN.isEmpty());
        assertEquals(List.of(QuestEvents.quests(ALEX, "list"), QuestEvents.quests(STEVE, "list"),
                QuestEvents.quests(STEVE, "list")), logged);
    }

    @Test
    void aBareQuestsFromABedrockPlayerOpensTheMenu() {
        assertEquals(BedrockMenu.OPEN, menu.words(STEVE, ""));
        assertEquals(BedrockMenu.OPEN, menu.words(STEVE, null));
        assertEquals("claim 2", menu.words(STEVE, "claim 2"));
        assertEquals("", menu.words(ALEX, ""));
    }

    @Test
    void badMenusAreRefused() {
        String[] bad = {
            null, "", STEVE.toString(), "steve " + command(STEVE, MENU).split(" ")[1],
            STEVE + " not-base64!", command(STEVE, "[1]"), command(STEVE, "{\"title\":\"Q\",\"text\":\"t\"}"),
            command(STEVE, "{\"title\":\"Q\",\"text\":\"t\",\"buttons\":[{\"text\":\"x\"}]}"),
            command(STEVE, "{\"title\":\"" + "Q".repeat(65) + "\",\"text\":\"t\",\"buttons\":[]}"),
            command(STEVE, "{\"title\":\"Q\",\"text\":\"t\",\"buttons\":["
                    + "{\"text\":\"x\",\"words\":\"x\"},".repeat(41) + "{\"text\":\"x\",\"words\":\"x\"}]}"),
            command(STEVE, "{\"title\":\"Q\",\"text\":\"t\",\"buttons\":[{\"text\":\"x\",\"words\":\""
                    + "x".repeat(101) + "\"}]}"),
            STEVE + " " + "A".repeat(BedrockMenu.MAX_MENU + 4),
        };
        for (String words : bad) {
            assertThrows(BadInput.class, () -> menu.show(words, logged::add), String.valueOf(words));
        }
        assertTrue(SHOWN.isEmpty());
    }

    @Test
    void theMenuIsTheOneInTheProtocol() throws IOException {
        String protocol = Files.readString(Path.of("..", "PROTOCOL.md"), StandardCharsets.UTF_8);
        assertTrue(protocol.contains("quests " + BedrockMenu.COMMAND + " " + command(STEVE, MENU)));
        assertTrue(protocol.contains(QuestEvents.quests(STEVE, BedrockMenu.OPEN)));
    }
}
