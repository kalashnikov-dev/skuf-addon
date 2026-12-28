package com.arturgpt.skufaddon.common.machine.multiblock.endgame;

import net.minecraft.server.MinecraftServer;
import net.minecraft.world.level.dimension.DimensionType;
import net.minecraft.world.level.storage.LevelResource;

import java.io.IOException;
import java.nio.file.Files;
import java.util.zip.GZIPInputStream;

/** Install on the first journey before requesting the destination chunks. No level.dat or player data. */
public final class Novokopiyskoe {

    private Novokopiyskoe() {}

    static boolean seed(MinecraftServer server) {
        var root = server.getWorldPath(LevelResource.ROOT);
        var dir = DimensionType.getStorageFolder(VillageTravel.PGT, root).resolve("region");
        try {
            var marker = dir.resolve("novokopiyskoe-v1.installed");
            if (Files.exists(marker)) return true;
            Files.createDirectories(dir);
            for (int x = -3; x <= -1; x++) {
                for (int z = -6; z <= -4; z++) {
                    var name = "r." + x + "." + z + ".mca";
                    var destination = dir.resolve(name);
                    if (Files.exists(destination)) continue;
                    var tmp = Files.createTempFile(dir, "pgt-", ".tmp");
                    try {
                        try (var raw = Novokopiyskoe.class.getResourceAsStream("/novokopiyskoe/" + name + ".gz")) {
                            if (raw == null) throw new IOException("Missing " + name);
                            try (var in = new GZIPInputStream(raw); var out = Files.newOutputStream(tmp)) {
                                in.transferTo(out);
                            }
                        }
                        Files.move(tmp, destination);
                    } finally {
                        Files.deleteIfExists(tmp);
                    }
                }
            }
            Files.createFile(marker);
            return true;
        } catch (IOException ex) {
            com.mojang.logging.LogUtils.getLogger().error("Cannot seed Novokopiyskoe. Existing regions were preserved",
                    ex);
            return false;
        }
    }
}
