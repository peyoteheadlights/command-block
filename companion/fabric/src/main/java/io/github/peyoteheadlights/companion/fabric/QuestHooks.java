package io.github.peyoteheadlights.companion.fabric;

import com.mojang.brigadier.CommandDispatcher;
import com.mojang.brigadier.arguments.StringArgumentType;
import com.mojang.brigadier.exceptions.CommandSyntaxException;
import io.github.peyoteheadlights.companion.QuestEvents;
import net.minecraft.commands.CommandSourceStack;
import net.minecraft.commands.Commands;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.damagesource.DamageSource;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.player.Player;

/**
 * Quest moments for the agent, written to the server log (see PROTOCOL.md,
 * "Quest events"). They work with or without a modpack's settings file.
 */
final class QuestHooks {
    private QuestHooks() {
    }

    /** A mob died: tell the agent when a player killed one with a custom name. */
    static void died(LivingEntity mob, DamageSource source) {
        if (mob instanceof Player || !mob.hasCustomName() || !(source.getEntity() instanceof ServerPlayer player)) {
            return;
        }
        String line = QuestEvents.kill(player.getUUID(), EntityType.getKey(mob.getType()).toString(),
                mob.getCustomName().getString());
        if (line != null) {
            CompanionServer.LOG.info(line);
        }
    }

    /** /quests [words]: the agent answers the player with a private message. */
    static void register(CommandDispatcher<CommandSourceStack> dispatcher) {
        dispatcher.register(Commands.literal("quests")
                .executes(context -> asked(context.getSource(), ""))
                .then(Commands.argument("words", StringArgumentType.greedyString())
                        .executes(context -> asked(context.getSource(), StringArgumentType.getString(context, "words")))));
    }

    private static int asked(CommandSourceStack source, String words) throws CommandSyntaxException {
        CompanionServer.LOG.info(QuestEvents.quests(source.getPlayerOrException().getUUID(), words));
        return 1;
    }
}
