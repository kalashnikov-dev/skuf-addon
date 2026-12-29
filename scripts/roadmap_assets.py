"""Bundle the game model layers used by the offline roadmap. No client or network required."""
import base64
import json
import os
import re
from pathlib import Path
from zipfile import ZipFile

# Parent icon sets from GTCEu MaterialIconSet. Missing models inherit their parent's layers.
PARENT = {"gem_vertical": "emerald", "emerald": "diamond", "diamond": "shiny",
          "shiny": "metallic", "radioactive": "metallic", "rough": "fine"}


def model_assets(resources, material_source, ids, quests, previous):
    xmcl = Path(os.getenv("XMCL_HOME", Path.home() / ".minecraftx"))
    mods = xmcl / "instances/GregTech CEu Modern Community Pack-1.14.5/mods"
    gt = Path(os.getenv("GTCEU_JAR", mods / "gtceu-1.20.1-7.5.1.jar"))
    mc = Path(os.getenv("MINECRAFT_JAR", xmcl / "versions/1.20.1/1.20.1.jar"))
    # Updating quest text on another PC must not silently discard the embedded pack.
    if not gt.is_file() or not mc.is_file():
        if not previous:
            raise FileNotFoundError("Set GTCEU_JAR and MINECRAFT_JAR to the local client archives")
        print("Using previously embedded item models (local JARs unavailable)")
        return previous

    textures, models = {}, {}
    with ZipFile(gt) as greg, ZipFile(mc) as vanilla:
        def asset(ref, kind, extension):
            ns, path = ref.split(":")
            file = f"{kind}/{path}.{extension}"
            if ns == "skufaddon":
                return (resources / file).read_bytes()
            return {"gtceu": greg, "minecraft": vanilla}[ns].read(f"assets/{ns}/{file}")

        def texture(ref):
            if ref not in textures:
                raw = asset(ref, "textures", "png")
                textures[ref] = "data:image/png;base64," + base64.b64encode(raw).decode()
            return ref

        def layers(obj):
            parent = obj.get("parent", "")
            base = {}
            if parent.startswith(("gtceu:item/material_sets/", "gtceu:block/casings/", "skufaddon:block/machine/part/")):
                base = layers(json.loads(asset(parent, "models", "json")))
            return {**base, **obj.get("textures", {})}

        def block(name):
            ref = json.loads(asset(f"skufaddon:item/{name}", "models", "json"))["parent"]
            obj = json.loads(asset(ref, "models", "json"))
            if "variants" in obj:
                variants = obj["variants"]
                variant = variants.get("recipe_logic_status=idle") or variants["is_formed=false"]
                obj = variant["model"]
            tex = layers(obj)
            # The inventory view sees the front, side and upper faces of idle machines.
            tile = tex.get("all") or tex.get("side") or tex.get("strut") or tex.get("pipe")
            faces = []
            for side in ("front", "side", "top"):
                face = [texture(tex.get(side, tile))]
                overlay = "overlay_" + side
                keys = [overlay, overlay + "_emissive"]
                if side == "front":
                    keys.append("overlay")
                for key in keys:
                    if key in tex:
                        face.append(texture(tex[key]))
                faces.append(face)
            models[name] = dict(faces=faces)
            if "elements" in obj:
                models[name]["boxes"] = [e["from"] + e["to"] for e in obj["elements"]]
                if "uv" in obj["elements"][0]["faces"]["north"]:
                    models[name]["fullUV"] = True

        wanted = {q["icon"] for q in quests.values()}
        for name in sorted(set(ids["blocks"]) | wanted):
            item = resources / "models/item" / (name + ".json")
            if ":" not in name and item.exists() and json.loads(item.read_bytes()).get(
                    "parent", "").startswith("skufaddon:block/"):
                block(name)

        lever = layers(json.loads(asset("minecraft:item/lever", "models", "json")))
        models["minecraft:lever"] = dict(layers=[texture(lever["layer0"])])
        for name, props in re.findall(r'new Material\.Builder\(SkufAddon.id\("(\w+)"\)\)(.*?)\.buildAndRegister',
                                      material_source, re.S):
            match = re.search(r"\.iconSet\(MaterialIconSet\.(\w+)\)", props)
            if not match:
                continue
            for form in ("ingot", "dust", "gem", "raw_ore"):
                item = f"raw_{name}" if form == "raw_ore" else f"{name}_{form}"
                if item not in wanted:
                    continue
                icon_set = match[1].lower()
                while f"assets/gtceu/models/item/material_sets/{icon_set}/{form}.json" not in greg.NameToInfo:
                    if icon_set == "dull":
                        raise ValueError(f"No GT model for {item}")
                    icon_set = PARENT.get(icon_set, "dull")
                ref = f"gtceu:item/material_sets/{icon_set}/{form}"
                model = layers(json.loads(asset(ref, "models", "json")))
                rgb = int(re.findall(r"\.color\(0x(\w+)\)", props)[-1], 16) & 0xFFFFFF
                models[item] = dict(layers=[texture(model[k]) for k in sorted(model)], tint=rgb)
    return dict(models=models, textures=textures)
