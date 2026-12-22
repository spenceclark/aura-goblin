"""Pinned source files shared by the Lua harness and pack generator."""

import hashlib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".reference"
FIXTURES = ROOT / "tests" / "fixtures"
EXAMPLES = ROOT / "examples"
BASE = "https://raw.githubusercontent.com/"
ADDON = "neroxrw/foreverauras/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras"
SOURCES = {
    "LibSerialize": (
        "rossnichols/LibSerialize/aa6e50dddad28f8dfa6c27c9b1e15ae40262b4a5",
        "5aa318ac8f511094a0e0f6437941754528a109fe4c3c307433b7451b3ccf8b4a",
    ),
    "LibDeflate": (
        "SafeteeWoW/LibDeflate/6831edcaa915154e7769d622e0de72ee5d25a882",
        "76f2114e527c2be1ac5cf768a68084946a3e19f63592834640020b7c9b5a450f",
    ),
    "Transmission": (ADDON, "a0a8d4953d3633edca50df433c4780fe65b3403d17bfb60f428215bf1afb518b"),
    "SecretAuraRanks": (ADDON, "60fa01d80668064fcb64784ef5e7d1e737bb2e938d187d1ae73e84db6f71cbec"),
    "SpellNameData": (ADDON, "1b58f3c4dc7212f2196d2b9578b05dc5fbc5eb2ed5fa492862672155d68f6213"),
    "BlizzardAuraDisplay": (
        ADDON,
        "9f1b217344999bd370a8fc3065c847a026163228d7c19d41cc9c3a8de8847df7",
    ),
    "SecretAuraAppearance": (
        ADDON,
        "76e2893f1ff857b483cd6f2d67f5efa1c8a42f64cdc4ede08bd1b9eeffdf598e",
    ),
    "SecretAuraSingle": (ADDON, "30549d78b3e3c17f24bc9d22e68922218dce35f781205b69b8ac032fb69576af"),
    "SecretAuraConditions": (
        ADDON,
        "3a88d868bb22a866268b4118b5d5afdbf0211114efd44636cbd3fdd5a4135ad1",
    ),
}


HARNESS = tuple(SOURCES)
for name, (folder, digest) in {
    "GenericTrigger": (".", "ca380669a2fc80edf1119ba82390669b569e9ea5269ca923e7ce30b14763874e"),
    "Conditions": (".", "971e1779f83caf4a8f25f913f6e1b38360941bfb8dfdbf4f8df417ca2fa4c6d2"),
    "Animations": (".", "3766ed8344c414a6f3c62adaefdf6c270393a80ed85ff1d1ec891aa13332b18b"),
    "ForeverAuras": (".", "67dc5e75b0db801420c0d57584f83faf67c4a3cdfeb0a5cbd8eb5bba6614a5f9"),
    "RegionPrototype": (
        "RegionTypes",
        "7bf9c347e6c74d6297ac53b37627e7504a71b4fab5dcdcebe2ee8a708d24e795",
    ),
    "Icon": ("RegionTypes", "90e347fc574b31d1ce6fbff5719c2dc46a18b8f3d3d260b6072b4786244de0fa"),
    "Text": ("RegionTypes", "7d9af87eb96347b442b92b638dcfe298a8980c3abf4e7514e9d681f56c43e59d"),
    "SubText": (
        "SubRegionTypes",
        "be91281aa572abff33c08cb57ab8dbc17e97fc6b4f3b1324a366aa691d5018dc",
    ),
    "DynamicGroup": (
        "RegionTypes",
        "66bc555c87fa23f692eb36c25df453c012424a767a7d737d06ee0f3404af58fc",
    ),
}.items():
    SOURCES[name] = (ADDON if folder == "." else ADDON + "/" + folder, digest)


# Schema migrations for the harness only. They are not runtime pack data.
MIGRATION = {
    "Modernize": (ADDON, "94e9d38770438fd3b7b0fbf45a0f482ffd7a9352533014c781a139b299453f6e"),
    "CooldownViewerTrigger": (
        ADDON,
        "356ce42157bb391db51e2e63909c2d0bc69fbda45d35253049a75b438b56c06d",
    ),
}


# The builder has its own release ID. Adding inputs here must not repin the M1 pack.
CATALOGUE = {
    "DefaultOptions": (ADDON, "cf95d535fe8b20ac9391ed71d73fc3f941a9b586f74a2e4e0eb623a452e83436"),
    "DurationText": (ADDON, "70c6a8e00dda2becda45f29d4624cff258b484a1729312303e896601c61e071e"),
    "Prototypes": (ADDON, "13fe2cfb870f2ab6826b8d0c889b446db2229917252253407ab21313c4d620f6"),
    "Types": (ADDON, "582eb30e8653e86e84b60440956a0c49c5d5798bd630c603b14bf637b1e3a128"),
    "AuraBar": (
        ADDON + "/RegionTypes",
        "0ace05f0b5642bd53f638b49fe2b8a6c709f127b704a948b6b592277c2958950",
    ),
    "Glow": (
        ADDON + "/SubRegionTypes",
        "45c7697a360d33d353d468a837e507b4f722acd8a5148e2348337724ecaf122e",
    ),
    "TriggerSecretWarnings": (
        ADDON + "Options",
        "be7f4ba372d24bcccdc2d23956da0d9b580024237e3478e5e6c0b3b9922975c2",
    ),
}


APPEARANCE_SOURCES = {
    "SecretAuraGlow": (ADDON, "c752edc83b702e7a68186f87637fcfa7ad8848757bc6602881104e2dd0c5aeae"),
}

# Independent checks for the typed border adapter. The options and renderer
# are both named Border.lua upstream.
BORDER_SOURCES = {
    "Border": (
        ADDON + "/SubRegionTypes",
        "b99298d36fa7ccd0dc4c57a746a3186228c0764efabc96e69dd232e120c6c1f5",
    ),
    "BorderOptions": (
        ADDON + "Options/SubRegionOptions",
        "7b3ed4915fac7208abb6ca4ffb610a4d994fecc3f99c6a1d06dda14792ec0e46",
    ),
    "SubRegionPrototype": (
        ADDON + "/SubRegionTypes",
        "50fb29198909aef25168ec7a623e13027c19f4ee85c87c3e460f1b245c266906",
    ),
}


def source(name: str, fetch: bool) -> bytes:
    repo, digest = (SOURCES | MIGRATION | CATALOGUE | BORDER_SOURCES | APPEARANCE_SOURCES)[name]
    path = CACHE / f"{name}.lua"
    if fetch:
        filename = "Border.lua" if name == "BorderOptions" else path.name
        with urllib.request.urlopen(f"{BASE}{repo}/{filename}", timeout=30) as response:
            data = response.read()
    else:
        data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise RuntimeError(f"Unexpected digest for {path.name}")
    if fetch:
        CACHE.mkdir(exist_ok=True)
        path.write_bytes(data)
    return data
