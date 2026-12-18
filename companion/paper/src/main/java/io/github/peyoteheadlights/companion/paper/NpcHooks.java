package io.github.peyoteheadlights.companion.paper;

import io.github.peyoteheadlights.companion.QuestEvents;
import java.lang.reflect.Method;
import java.util.UUID;
import java.util.logging.Logger;
import org.bukkit.entity.Player;
import org.bukkit.event.Event;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.plugin.Plugin;
import org.bukkit.plugin.java.JavaPlugin;

/**
 * Tells the agent when a player right-clicks a FancyNpcs NPC (see
 * PROTOCOL.md, "Quest events"). The name is the one the owner gave in
 * /npc create, which players can't change.
 *
 * <p>FancyNpcs is only on some servers, so its click event is looked up by
 * name when the plugin is there, instead of building against its jar.
 */
final class NpcHooks implements Listener {
    private static final String EVENT = "de.oliver.fancynpcs.api.events.NpcInteractEvent";

    private final Logger log;
    private final QuestEvents.Quiet talks = new QuestEvents.Quiet(QuestEvents.NPC_QUIET_MILLIS);
    private final Method player;
    private final Method npc;
    private final Method data;
    private final Method name;
    private final Method click;

    private NpcHooks(Logger log, Class<?> event) throws NoSuchMethodException {
        this.log = log;
        player = event.getMethod("getPlayer");
        npc = event.getMethod("getNpc");
        data = npc.getReturnType().getMethod("getData");
        name = data.getReturnType().getMethod("getName");
        click = event.getMethod("getInteractionType");
    }

    /** Starts listening when FancyNpcs is on the server; does nothing otherwise. */
    static void start(JavaPlugin plugin) {
        Plugin fancy = plugin.getServer().getPluginManager().getPlugin("FancyNpcs");
        if (fancy == null) {
            return;
        }
        try {
            Class<? extends Event> type = Class.forName(EVENT, true, fancy.getClass().getClassLoader())
                    .asSubclass(Event.class);
            NpcHooks hooks = new NpcHooks(plugin.getLogger(), type);
            plugin.getServer().getPluginManager().registerEvent(type, hooks, EventPriority.MONITOR,
                    (listener, event) -> hooks.clicked(event), plugin, true);
        } catch (ReflectiveOperationException | ClassCastException e) {
            plugin.getLogger().warning("This FancyNpcs version isn't supported, so NPC quests can't count: " + e);
        }
    }

    private void clicked(Event event) {
        try {
            if (!"RIGHT_CLICK".equals(String.valueOf(click.invoke(event)))) {
                return; // hitting an NPC isn't talking to it
            }
            UUID who = ((Player) player.invoke(event)).getUniqueId();
            String line = QuestEvents.npc(who, (String) name.invoke(data.invoke(npc.invoke(event))));
            if (talks.due(line, System.currentTimeMillis())) {
                log.info(line);
            }
        } catch (ReflectiveOperationException | ClassCastException e) {
            log.warning("Couldn't read a FancyNpcs click: " + e);
        }
    }
}
