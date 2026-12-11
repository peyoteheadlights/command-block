package io.github.peyoteheadlights.companion.paper;

import io.github.peyoteheadlights.companion.QuestEvents;
import io.papermc.paper.command.brigadier.BasicCommand;
import io.papermc.paper.command.brigadier.CommandSourceStack;
import io.papermc.paper.plugin.lifecycle.event.types.LifecycleEvents;
import java.util.logging.Logger;
import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.serializer.plain.PlainTextComponentSerializer;
import org.bukkit.entity.LivingEntity;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.entity.EntityDeathEvent;
import org.bukkit.plugin.java.JavaPlugin;

/**
 * Quest moments for the agent, written to the server log (see PROTOCOL.md,
 * "Quest events"). They work with or without a modpack's settings file.
 */
final class QuestHooks implements Listener, BasicCommand {
    private final Logger log;

    private QuestHooks(Logger log) {
        this.log = log;
    }

    static void start(JavaPlugin plugin) {
        QuestHooks hooks = new QuestHooks(plugin.getLogger());
        plugin.getServer().getPluginManager().registerEvents(hooks, plugin);
        plugin.getLifecycleManager().registerEventHandler(LifecycleEvents.COMMANDS,
                event -> event.registrar().register("quests", "Lists this server's quests and claims them.", hooks));
        NpcHooks.start(plugin);
        hooks.log.info(QuestEvents.ON);
    }

    /** A mob died: tell the agent when a player killed one with a custom name. */
    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onDeath(EntityDeathEvent event) {
        LivingEntity mob = event.getEntity();
        Component name = mob.customName();
        Player player = mob.getKiller();
        if (mob instanceof Player || name == null || player == null) {
            return;
        }
        String line = QuestEvents.kill(player.getUniqueId(), mob.getType().getKey().toString(),
                PlainTextComponentSerializer.plainText().serialize(name));
        if (line != null) {
            log.info(line);
        }
    }

    /** /quests [words]: the agent answers the player with a private message. */
    @Override
    public void execute(CommandSourceStack source, String[] args) {
        if (source.getExecutor() instanceof Player player) {
            log.info(QuestEvents.quests(player.getUniqueId(), String.join(" ", args)));
        }
    }
}
