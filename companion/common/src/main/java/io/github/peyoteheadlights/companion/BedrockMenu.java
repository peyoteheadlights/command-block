package io.github.peyoteheadlights.companion;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParseException;
import com.google.gson.JsonParser;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.function.Consumer;
import java.util.function.Predicate;

/**
 * The quest menu for Bedrock players who join through Geyser and Floodgate
 * (see PROTOCOL.md, "Bedrock menu"). The agent sends each menu as a console
 * command, and Floodgate shows it as a Bedrock form. A button logs the same
 * /quests line the player would get by typing it, so the menu can do
 * nothing a player can't already do in chat. Floodgate and Cumulus (its
 * forms) are asked for by name, so the Companion still loads without them.
 */
public final class BedrockMenu {
    /** The first word of the console command: /quests form <player id> <menu>. */
    public static final String COMMAND = "form";
    /** The words a bare /quests from a Bedrock player becomes. */
    public static final String OPEN = "menu";
    /** Asked for when the menu can't be shown: the quests in chat. */
    public static final String LIST = "list";
    static final int MAX_MENU = 16_000;
    static final int MAX_TITLE = 64;
    static final int MAX_TEXT = 6_000;
    static final int MAX_BUTTONS = 40;
    static final int MAX_BUTTON = 80;
    /** Floodgate's and Cumulus's classes, by what we use them for. */
    static final Map<String, String> FLOODGATE = Map.of(
            "api", Bedrock.FLOODGATE_API,
            "simple", "org.geysermc.cumulus.form.SimpleForm",
            "simpleBuilder", "org.geysermc.cumulus.form.SimpleForm$Builder",
            "custom", "org.geysermc.cumulus.form.CustomForm",
            "customBuilder", "org.geysermc.cumulus.form.CustomForm$Builder",
            "builder", "org.geysermc.cumulus.form.util.FormBuilder",
            "customResponse", "org.geysermc.cumulus.response.CustomFormResponse");

    /** ask: when set, the button first asks the player to type something, which goes after the words. */
    record Button(String text, String words, String ask) {}

    record Menu(UUID player, String title, String text, List<Button> buttons) {}

    private final Map<String, String> classes;
    private final Predicate<UUID> bedrock;

    BedrockMenu(Map<String, String> classes) {
        this.classes = classes;
        this.bedrock = Bedrock.find(classes.get("api"));
    }

    public static BedrockMenu floodgate() {
        return new BedrockMenu(FLOODGATE);
    }

    /** A bare /quests from a Bedrock player opens the menu; anything else stays as typed. */
    public String words(UUID player, String words) {
        return (words == null || words.isBlank()) && bedrock.test(player) ? OPEN : words;
    }

    /**
     * Shows the menu in the console command's words (after "form") to its
     * player. false when Floodgate isn't there or the player isn't on Bedrock.
     *
     * @param log where the buttons' /quests lines go (the server log)
     */
    public boolean show(String words, Consumer<String> log) throws BadInput {
        Menu menu = read(words);
        try {
            Object form = start("simple");
            call("simpleBuilder", form, "title", menu.title());
            call("simpleBuilder", form, "content", menu.text());
            Method button = type("simpleBuilder").getMethod("button", String.class, Consumer.class);
            for (Button b : menu.buttons()) {
                Consumer<Object> clicked = response -> pressed(menu.player(), b, log);
                button.invoke(form, b.text(), clicked);
            }
            if (send(menu.player(), form)) {
                return true;
            }
        } catch (ReflectiveOperationException | RuntimeException | LinkageError e) {
            // Answered below with the quests in chat.
        }
        log.accept(QuestEvents.quests(menu.player(), LIST));
        return false;
    }

    private void pressed(UUID player, Button b, Consumer<String> log) {
        if (b.ask() == null) {
            log.accept(QuestEvents.quests(player, b.words()));
            return;
        }
        try {
            Method typed = type("customResponse").getMethod("asInput", int.class);
            Object form = start("custom");
            call("customBuilder", form, "title", b.text());
            type("customBuilder").getMethod("input", String.class, String.class).invoke(form, b.ask(), "");
            Consumer<Object> done = response -> {
                try {
                    Object text = typed.invoke(response, 0);
                    if (text instanceof String s && !s.isBlank()) {
                        log.accept(QuestEvents.quests(player, b.words() + " " + s));
                    }
                } catch (ReflectiveOperationException | RuntimeException e) {
                    // Nothing typed we can read: nothing is sent.
                }
            };
            call("customBuilder", form, "validResultHandler", done);
            send(player, form);
        } catch (ReflectiveOperationException | RuntimeException | LinkageError e) {
            // Floodgate went away between the two forms: nothing is sent.
        }
    }

    private Class<?> type(String what) throws ClassNotFoundException {
        return Class.forName(classes.get(what));
    }

    private Object start(String what) throws ReflectiveOperationException {
        return type(what).getMethod("builder").invoke(null);
    }

    /** Cumulus's builders change themselves and return themselves, so the answer isn't needed. */
    private void call(String builder, Object form, String method, Object value) throws ReflectiveOperationException {
        Class<?> param = value instanceof String ? String.class : Consumer.class;
        type(builder).getMethod(method, param).invoke(form, value);
    }

    private boolean send(UUID player, Object form) throws ReflectiveOperationException {
        Class<?> api = type("api");
        Object floodgate = api.getMethod("getInstance").invoke(null);
        return floodgate != null && Boolean.TRUE.equals(
                api.getMethod("sendForm", UUID.class, type("builder")).invoke(floodgate, player, form));
    }

    /** The menu in "<player id> <base64 JSON>"; anything else is refused. */
    static Menu read(String words) throws BadInput {
        String[] parts = words == null ? new String[0] : words.strip().split(" ");
        if (parts.length != 2 || parts[1].length() > MAX_MENU) {
            throw new BadInput("a menu is a player id and the menu");
        }
        UUID player;
        JsonObject root;
        try {
            player = UUID.fromString(parts[0]);
            byte[] json = Base64.getDecoder().decode(parts[1]);
            root = JsonParser.parseString(new String(json, StandardCharsets.UTF_8)).getAsJsonObject();
        } catch (IllegalArgumentException | JsonParseException | IllegalStateException e) {
            throw new BadInput("a menu that can't be read");
        }
        JsonElement listed = root.get("buttons");
        if (listed == null || !listed.isJsonArray() || listed.getAsJsonArray().size() > MAX_BUTTONS) {
            throw new BadInput("a menu's buttons are a list of at most " + MAX_BUTTONS);
        }
        List<Button> buttons = new ArrayList<>();
        for (JsonElement e : (JsonArray) listed) {
            if (!e.isJsonObject()) {
                throw new BadInput("a button is an object");
            }
            JsonObject b = e.getAsJsonObject();
            String ask = b.has("ask") ? text(b, "ask", MAX_BUTTON) : null;
            buttons.add(new Button(text(b, "text", MAX_BUTTON), text(b, "words", QuestEvents.MAX_WORDS), ask));
        }
        return new Menu(player, text(root, "title", MAX_TITLE), text(root, "text", MAX_TEXT), List.copyOf(buttons));
    }

    private static String text(JsonObject o, String key, int max) throws BadInput {
        JsonElement e = o.get(key);
        if (e == null || !e.isJsonPrimitive() || !e.getAsJsonPrimitive().isString()
                || e.getAsString().length() > max) {
            throw new BadInput(key + " is text of at most " + max + " characters");
        }
        return e.getAsString();
    }
}
