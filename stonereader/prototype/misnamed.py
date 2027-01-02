"""Hearthstone's clips that are named after the wrong card, and the card they're for.

Each card's definition leads to the clips it plays. Following all of them, in January
2027, showed every clip that has one card's id in its name and is only ever played by
another. These are the ones that matter to a card you can collect or buy in the tavern.
"""

# The start of a clip's name, from the id in it. The longest start that fits counts, so
# a card can keep some of its clips.
MISNAMED = {
    # Cards that changed places, or moved along by one.
    "ICC_019": "ICC_094",  # Fallen Sun Cleric
    "ICC_094": "ICC_019",  # Skelemancer
    "ICC_807": "ICC_808",  # Crypt Lord
    "ICC_808": "ICC_807",  # Strongshell Scavenger
    "OG_042": "OG_133",  # N'Zoth, the Corruptor
    "OG_133": "OG_042",  # Y'Shaarj, Rage Unbound
    "UNG_070": "UNG_208",  # Stone Sentinel
    "UNG_208": "UNG_070",  # Tol'vir Stoneshaper
    "UNG_079": "UNG_205",  # Glacial Shard
    "UNG_205": "UNG_079",  # Frozen Crusher
    "VAC_301": "VAC_954",  # Cabaret Headliner
    "VAC_954": "VAC_301",  # Razzle-Dazzler
    "GVG_072_Play": "GVG_069",  # Antique Healbot
    "GVG_072_Attack_02": "GVG_069",
    "GVG_072_Death_04": "GVG_069",
    "GVG_069": "GVG_013",  # Cogmaster
    "ICC_027_Male": "ICC_029",  # Cobalt Scalebane
    "ICC_029": "ICC_901",  # Drakkari Enchanter
    "ICC_901": "ICC_085t",  # Ghoul Infestor
    "ICC_068_Female": "ICC_912",  # Corpsetaker
    "ICC_912": "ICC_088",  # Voodoo Hexxer
    # Minions.
    "AV_264": "AV_265",  # Ur'zul Giant
    "BE_850_PurifiedGrimlynx": "BE_850t",  # Curious Grimlynx
    "BG30_008": "BGDUO31_205",  # Selfless Sightseer
    "BGS_115": "BGS_202",  # Mythrax the Unraveler
    "BOT_296": "DAL_770",  # Omega Devastator
    "BOT_606_Female": "BOT_035",  # Venomizer
    "CATA_151_AzsharasTentacles": "CATA_151t",  # Azshara's Tentacle
    "ICC_023_Male": "ICC_031",  # Night Howler
    "ICC_092": "ICC_038",  # Righteous Protector
    "ICC_214_Female": "ICC_913",  # Tainted Zealot
    "ICC_243_Male": "ICC_825",  # Abominable Bowman
    "KAR_070_a": "KAR_069",  # Swashburglar
    "KAR_A10_05_WhiteKnight": "KAR_057",  # Ivory Knight
    "LOE_089_2": "LOE_089t2",  # Wily Runt
    "LOE_089_3": "LOE_089t3",  # Grumbly Runt
    "LOE_089_Play2": "LOE_089t",  # Rascally Runt
    "LOE_089_Attack2": "LOE_089t",
    "LOE_089_Death2": "LOE_089t",
    "TSC_929": "TSC_926",  # Smothering Starfish
    "TSC_937_CrabatoaClaw": "TSC_937t",  # Crabatoa's Claw
    "ULD_131": "ULD_139",  # Elise the Enlightened
    "ULD_217_PharaohCat": "ULD_186",  # Pharaoh Cat
    "UNG_856": "UNG_800",  # Terrorscale Stalker
    "UNG_907": "UNG_847",  # Blazecaller
    "UNG_928_Male": "UNG_072",  # Stonehill Defender
    "WON_003": "WON_345",  # Valstann Staghelm
    # Xavius has the id that Illidan Stormrage had.
    "EX1_614": "VAN_EX1_614",
    "EX1_614_Male_Satyr": "EX1_614",
    "EX1_614_Male_NightElf": "TB_HunterPrince_IllidanH",
    # Heroes.
    "HERO_01n_Male_Dwarf": "HERO_01o",  # Vanndar Stormpike
    "HERO_02aj": "HERO_02ak",  # Daring Fireheart
    "HERO_03aa_Female_BloodElf": "HERO_03ab",  # Center Stage Valeera
    "HERO_03ab": "HERO_03ac",  # MC Blingtron
    "HERO_03ac": "HERO_03ad",  # MC Garona
    "HERO_04ab_Female": "HERO_04ac",  # Fallen Yrel
    "HERO_04ac": "HERO_04ad",  # Fanboy Leeroy
    "HERO_04ad": "HERO_04ae",  # Disco Hammer Cariel
    "HERO_05ab_Male_HalfOrc": "HERO_05ac",  # Rockabilly Rexxar
    "HERO_05b": "HERO_05c",  # Sylvanas Windrunner
    "HERO_06j_Male_Tauren": "HERO_06n",  # Fauna Friend Guff
    "HERO_08ag_Male_Human": "HERO_08ah",  # Runemage Khadgar
    "HERO_08ah": "HERO_08al",  # Saraad
    "HERO_09_Hedanis": "HERO_09ab",  # Hedanis
    "HERO_11": "HERO_01a",  # Magni Bronzebeard
    "HERO_11_Male": "HERO_11",  # The Lich King
    "HERO_11n_SaiShadestorm": "HERO_11r_SaiShadestorm",  # Festive Sai
    "TRLA_204h_Male_Troll_Play": "TRL_065",  # Zul'jin
    "TRLA_204h_Male_Troll_Attack_01": "TRL_065",
    "TRLA_204h_Male_Troll_Death_Short": "TRL_065",
}
