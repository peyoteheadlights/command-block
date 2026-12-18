package io.github.peyoteheadlights.companion.fabric;

import com.mojang.brigadier.CommandDispatcher;
import com.mojang.brigadier.arguments.StringArgumentType;
import com.mojang.brigadier.exceptions.CommandSyntaxException;
import io.github.peyoteheadlights.companion.BadInput;
import io.github.peyoteheadlights.companion.BedrockMenu;
import io.github.peyoteheadlights.companion.QuestEvents;
import java.util.List;
import java.util.UUID;
import net.minecraft.commands.CommandSourceStack;
import net.minecraft.commands.Commands;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.Registries;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.damagesource.DamageSource;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.player.Player;
import net.minecraft.world.level.StructureManager;
import net.minecraft.world.level.levelgen.structure.BoundingBox;
import net.minecraft.world.level.levelgen.structure.Structure;
import net.minecraft.world.level.levelgen.structure.StructureStart;

/**
 * Quest moments for the agent, written to the server log (see PROTOCOL.md,
 * "Quest events"). They work with or without a modpack's settings file.
 */
final class QuestHooks {
    /** Easy NPC's entities all have this namespace, like easy_npc:humanoid. */
    private static final String NPC_NAMESPACE = "easy_npc";
    private static final QuestEvents.Quiet TALKS = new QuestEvents.Quiet(QuestEvents.NPC_QUIET_MILLIS);
    private static final QuestEvents.Quiet PLACES = new QuestEvents.Quiet(QuestEvents.STRUCTURE_QUIET_MILLIS);
    private static final BedrockMenu MENU = BedrockMenu.floodgate();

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

    /** A player right-clicked an entity: tell the agent when it's an Easy NPC. */
    static void used(Player player, InteractionHand hand, Entity entity) {
        if (player.level().isClientSide() || hand != InteractionHand.MAIN_HAND
                || !NPC_NAMESPACE.equals(EntityType.getKey(entity.getType()).getNamespace())) {
            return;
        }
        String line = QuestEvents.npc(player.getUUID(), entity.getName().getString());
        if (TALKS.due(line, System.currentTimeMillis())) {
            CompanionServer.LOG.info(line);
        }
    }

    /** Called every 2 seconds: tell the agent which structure each player is in, if any. */
    static void explore(List<ServerPlayer> players) {
        long now = System.currentTimeMillis();
        for (ServerPlayer player : players) {
            ServerLevel level = (ServerLevel) player.level();
            StructureManager structures = level.structureManager();
            BlockPos pos = player.blockPosition();
            // Every structure here, not just the first: a mineshaft can run through a dungeon.
            for (Structure structure : structures.getAllStructuresAt(pos).keySet()) {
                StructureStart start = structures.getStructureWithPieceAt(pos, holder -> holder.value() == structure);
                if (!start.isValid()) {
                    continue;
                }
                Object id = level.registryAccess().lookupOrThrow(Registries.STRUCTURE).getKey(structure);
                BoundingBox box = start.getBoundingBox();
                String line = QuestEvents.structure(player.getUUID(), String.valueOf(id), box.minX(), box.minZ());
                if (PLACES.due(line, now)) {
                    CompanionServer.LOG.info(line);
                }
            }
        }
    }

    /**
     * /quests [words]: the agent answers the player with a private message,
     * or a Bedrock player with a menu. With no player (the console),
     * /quests form shows the agent's menu to a Bedrock player (PROTOCOL.md,
     * "Bedrock menu"); a player typing it gets the normal answer.
     */
    static void register(CommandDispatcher<CommandSourceStack> dispatcher) {
        dispatcher.register(Commands.literal("quests")
                .executes(context -> asked(context.getSource(), ""))
                .then(Commands.literal(BedrockMenu.COMMAND)
                        .requires(source -> source.getEntity() == null)
                        .then(Commands.argument("menu", StringArgumentType.greedyString())
                                .executes(context -> show(StringArgumentType.getString(context, "menu")))))
                .then(Commands.argument("words", StringArgumentType.greedyString())
                        .executes(context -> asked(context.getSource(), StringArgumentType.getString(context, "words")))));
    }

    private static int asked(CommandSourceStack source, String words) throws CommandSyntaxException {
        UUID id = source.getPlayerOrException().getUUID();
        CompanionServer.LOG.info(QuestEvents.quests(id, MENU.words(id, words)));
        return 1;
    }

    private static int show(String menu) {
        try {
            return MENU.show(menu, CompanionServer.LOG::info) ? 1 : 0;
        } catch (BadInput e) {
            CompanionServer.LOG.warn("Refused a Bedrock menu: {}", e.getMessage());
            return 0;
        }
    }
}
