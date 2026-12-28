"""Pack the town from the author's original Java 1.18.2 region files.
Source: https://minecraft-inside.ru/maps/188047-russkiy-gorod-pgt.-novokopiyskoe.html
Usage: python scripts/prepare_pgt.py PATH_TO_REGION (requires nbtlib).
No level.dat, entities, commands, inventory, loot or datapacks are imported.
The game upgrades the retained chunk states and signs with vanilla DataFixer.
"""
from pathlib import Path
import gzip
import io
import json
import sys
import zlib
import nbtlib as n

OUT = Path(__file__).resolve().parents[1] / 'src/main/resources/novokopiyskoe'
OUT.mkdir(exist_ok=True)
def plain(obj):
    if isinstance(obj, dict):
        return obj.get("text", "") + plain(obj.get("extra", []))
    if isinstance(obj, list):
        return "".join(map(plain,obj))
    return str(obj)

def sanitize(data, x, z):
    c = n.File.parse(io.BytesIO(data))
    assert c["DataVersion"] == 2975 and c["xPos"] == x and c["zPos"] == z
    if c["Status"] != "full":
        return None
    signs = []
    for ent in c["block_entities"]:
        if ent['id'] != 'minecraft:sign':
            continue
        sign = n.Compound({key:ent[key] for key in ('id', 'x','y','z')})
        for i in range(1,5):
            k = f'Text{i}'
            sign[k] = n.String(json.dumps({"text":plain(json.loads(ent[k]))},ensure_ascii=False))
        signs.append(sign)
    sections = n.List[n.Compound]()
    for sec in c["sections"]:
        if not (0 <= sec['Y'] < 16) or 'block_states' not in sec:
            continue
        states = sec['block_states']
        for block in states['palette']:
            name = block['Name']
            if not name.startswith('minecraft:') or name.endswith(('command_block','structure_block','jigsaw','spawner','nether_portal','end_portal','end_gateway','barrier')):
                block.clear()
                block['Name'] = n.String('minecraft:stone')
        if x == -658//16 and z == -2540//16 and sec["Y"] == 4:
            # One yellow pad in the pavement identifies the return bus. Resize the palette if needed.
            pal = states["palette"]
            bits = max(4,(len(pal)-1).bit_length())
            per = 64//bits
            values = [(int(states["data"][i//per]) >> ((i%per)*bits)) & ((1<<bits)-1) for i in range(4096)]
            for dx in range(-1,2):
                for dz in range(-1,2):
                    values[512+(-2540%16+dz)*16+(-658%16+dx)] = len(pal)
            pal.append(n.Compound(Name=n.String("minecraft:yellow_concrete")))
            bits = max(4,(len(pal)-1).bit_length())
            per = 64//bits
            words = [sum(v << (j*bits) for j,v in enumerate(values[i:i+per])) for i in range(0,4096,per)]
            states["data"] = n.LongArray([w if w<2**63 else w-2**64 for w in words])
        sections.append(n.Compound({'Y':sec['Y'],'block_states':states, 'biomes':n.Compound(
            palette=n.List[n.String]([n.String('minecraft:mushroom_fields')]))}))
    # The target flat dimension starts at Y=0. Let ChunkSerializer recompute heightmaps and lighting.
    out = n.File({key:c[key] for key in ('Status','xPos','zPos','DataVersion')})
    out.update(yPos=n.Int(0), sections=sections, block_entities=n.List[n.Compound](signs),
               structures=n.Compound(starts=n.Compound(), References=n.Compound()))
    buf = io.BytesIO()
    out.write(buf)
    return zlib.compress(buf.getvalue(), 8)

def convert(folder, x, z):
    name=f'r.{x}.{z}.mca'
    data=(folder/name).read_bytes()
    region=bytearray(8192)
    for i in range(1024):
        offset = int.from_bytes(data[i*4:i*4+3],'big')*4096
        if not offset:
            continue
        assert data[offset+4] == 2
        size=int.from_bytes(data[offset:offset+4],'big')
        compressed=sanitize(zlib.decompress(data[offset+5:offset+4+size]),x*32+i%32,z*32+i//32)
        if compressed is None:
            continue
        length=len(compressed)+1
        region[i*4:i*4+4]=(len(region)//4096).to_bytes(3,'big') + bytes([(length+4099)//4096])
        region.extend(length.to_bytes(4,'big') + b'\2' + compressed)
        region.extend(bytes(-len(region)%4096))
    (OUT/(name+'.gz')).write_bytes(gzip.compress(region,mtime=0))
    print(name,flush=True)

if __name__ == '__main__':
    for x in (-2,-3,-1):
        for z in (-5,-6,-4):
            convert(Path(sys.argv[1]),x,z)
