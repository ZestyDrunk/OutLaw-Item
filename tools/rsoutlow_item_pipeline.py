# -*- coding: utf-8 -*-
"""
outlawstone.com (RED STONE ブラウザ版) アイテムDB 一括生成パイプライン（専用・自作）

フォルダ構成:
    <root>/index.html            出力（公開物・トップはこれのみ）
    <root>/tools/rsoutlow_item_pipeline.py      このスクリプト
    <root>/tools/item_viewer_template.html      出力HTMLの外枠テンプレート
    <root>/data/item.dat         /data/scenario/red stone/item.dat
                                 (3,520,921 bytes, 6バイトヘッダ + 暗号化ストリーム)
    <root>/data/textdata.dat     効果/OP 説明文テンプレート (267,890 bytes)
    <root>/data/iconitem.smi     アイテムアイコン (4,210,698 bytes)
    <root>/data/itemtype.sad     アイコンバッジのアニメーション (89,377 bytes, 16bpp SAD)
    <root>/debug/index_debug.json  --debug-json 指定時のみ出力（任意・公開不要）

使い方:
    python tools/rsoutlow_item_pipeline.py
    python tools/rsoutlow_item_pipeline.py --debug-json
    python tools/rsoutlow_item_pipeline.py --out index_test.html --debug-json

処理の流れ（内部で段階分け）:
    1. item.dat 復号・解析（426バイト固定長 × 4,832件）＋ OP レコード 639件（160バイト）
    2. textdata.dat からテンプレート群 (357=効果, 175=OP, 29) を抽出
    3. アイテム表示データ生成（基本情報/要求能力値/職業/補足、制限バッジ、アイコンバッジ判定）
    4. itemtype.sad からアイコンバッジのフレームを描画してアニメーション CSS を生成
    5. iconitem.smi から必要アイコンを PNG 化
    6. HTML へ埋め込んで出力

item.dat の形式（426バイト固定長レコード）:
    [0:6]   ヘッダ 6 バイト（71 4d ... 固定マジック）
    [6:]    ストリーム復号（decode_key=2）
              - アイテムレコード 426バイト × 4,832件（ID 0..4831 連番）
              - 直後に OP 件数 639 (u32)。OP レコードは 160バイト×639（レコード毎に key2 復号）
    レコード内（+76 以降の 350 バイトに各種パラメータ）:
        +0    Index(u32) / +4 Name(50B) / +54 OwnerGuild(18B) / +72 CommentAddress(u32)
        +76   Type(u16) / +78 EnableJob[18] / +96 BasePrice(u32) / +100 PriceComputeMethod
        +102  AttackRange / +104 DamageRange / +106 AttackSpeed_raw / +108,+110 AP
        +112  Durable / +120 RequiredLevel / +122 RequiredStatus(7×u16)
        +136  RequireAllignment / +138 IconShape / +140 FieldShape / +142 EquippedShape
        +144  questKind:2 + questIndex:14 / +146 StackLimit / +148 DropLevel
        +150  GenerateData 4枠×10B（Low,High,Low2,High2,EffectID）
        +198  UniqueOP 6枠×18B（EffectID + 8×u16）
        +306  PriceValue / +308 attr(DWORD) / +312 ExpireYear,Month,Day,Hour
        +320  EnchantMin,Max,EnchantLimitPrefixCode,PaletteIndex,BoostDurability
        +330  CorrectDropChance / +332 BaseItem / +334 ExtraGrade / +336 PremiumLevel
        +338  IsIDPublicItem / +340 flags(DWORD) / +344 IsExceptionItem(BOOL)
        +348  PremiumItemLevelForWithdraw / +350 Colorize/CoolTime / +352 CoolTimeSecond
        +354  NextEternalItemSerial / +356 GenderByte(0x10男/0x20女) / +358 JobMask(u32)
        +362  UpgradePenaltyItemSerial / +364,+366 Upgrade fields / +368 MoveFieldSerial
        +370  RequireMaxLevel / +372 ItemEffect (616=朱洛星) / +374 IsNotUseToGVG
        +376  Dummy[50]（全件 01 00…00）

アイコンバッジ（ゲームクライアントの表示仕様に準拠）:
    例外アイテム(+344)は全バッジ非表示。
    左上: クエスト(+144>>2 != 9999) → anim3 / ユニーク(装備種別 0..33,54..56 かつ
          UniqueOPスロット0 ≠ 0xFFFF、EXTRAを除く) → anim1 / EXTRA(+308 bit26, grade 0..12) → anim 5+grade
    右下: ULTIMATE(+340 bit7) → anim19 / DX(+308 bit24) → anim4
    itemtype.sad のアニメ 0..19 は RARE, UNIQUE, SUPER, QUEST, DX, EXTRA_10..EXTRA_1,
    EXTRA_SPECIAL, EXTRA_ABSOLUTE, EXTRA_UNLIMITED, SET, ULTIMATE。

注意:
    - 入力ファイルは読み取り専用（書き換えない）
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import struct
import sys
import time
from pathlib import Path

try:
    from PIL import Image
except Exception:  # Pillow が無い場合はアイコン/バッジ無しで続行
    Image = None

TOOLS_DIR = Path(__file__).resolve().parent
ROOT_DIR = TOOLS_DIR.parent
DATA_DIR = ROOT_DIR / "data"
DEBUG_DIR = ROOT_DIR / "debug"
DEFAULT_ITEM_DAT = DATA_DIR / "item.dat"
DEFAULT_TEXTDATA = DATA_DIR / "textdata.dat"
DEFAULT_SMI = DATA_DIR / "iconitem.smi"
DEFAULT_ITEMTYPE = DATA_DIR / "itemtype.sad"
DEFAULT_TEMPLATE = TOOLS_DIR / "item_viewer_template.html"
DEFAULT_OUT = ROOT_DIR / "index.html"

# 入力データのメタ情報（rs-revision）
ITEM_DAT_REVISION = "e6fbe9d8308ae2ae44da1b84"      # /data/scenario/red%20stone/item.dat
TEXTDATA_REVISION = "d4abead636fee3e399a5fe10"      # /data/textdata.dat
ICONITEM_REVISION = "f5dba51860f9f7830523d6ab"      # /data/misc/iconitem.smi
ITEMTYPE_REVISION = "41f80e08d00e1585ee483bf4"      # /data/interface/game/itemtype.sad
ITEM_DAT_CACHE_URL = "https://outlawstone.com/data/scenario/red%20stone/item.dat"

ITEM_HEADER_SIZE = 6
ITEM_RECORD_SIZE = 426
EXPECTED_ITEM_COUNT = 4832
OP_COUNT_AT_END_OF_ITEMS = 639  # アイテム直後に来る OP 件数（検証用）
OP_RECORD_SIZE = 160
ITEM_ENCODING = "cp932"

# 職業（19職）
JOBS19 = [
    ("剣士", 0), ("戦士", 0), ("ウィザード", 0), ("ウルフマン", 0),
    ("ビショップ", 0), ("天使", 0), ("シーフ", 0), ("武道家", 0),
    ("ランサー", 1), ("アーチャー", 1), ("ビーストテイマー", 1), ("サマナー", 1),
    ("プリンセス", 1), ("リトルウィッチ", 1), ("ネクロマンサー", 1), ("悪魔", 1),
    ("霊術師", 1), ("闘士", 1), ("光奏師", 0),
]
REQ_LABELS = ["力", "敏捷", "健康", "知恵", "知識", "カリスマ", "幸運"]

# 種別（+76）。0..56
TYPE_MAP = {
    0: "帽子", 1: "冠", 2: "グローブ", 3: "槍投", 4: "クロー", 5: "手首", 6: "ベルト", 7: "足",
    8: "首", 9: "指", 10: "耳", 11: "背中", 12: "ブロ", 13: "腕刺青", 14: "肩刺青", 15: "十字架",
    16: "鎧", 17: "職鎧", 18: "片手剣", 19: "盾", 20: "両手剣", 21: "杖", 22: "牙", 23: "棍棒",
    24: "翼", 25: "短剣", 26: "弓", 27: "矢", 28: "槍", 29: "笛", 30: "スリング", 31: "ボトル",
    32: "棒", 33: "鞭", 34: "原石", 35: "赤POT", 36: "青POT", 37: "水薬", 38: "能力アップ",
    39: "異常回復", 40: "復活系", 41: "鍵", 42: "帰還", 43: "必殺技の巻物", 44: "お菓子",
    45: "霊薬", 46: "魔法液", 47: "セッティング原石", 48: "その他特殊アイテム", 49: "クエストアイテム",
    50: "課金アイテム", 51: "エンチャント系", 52: "ロト系",
    54: "鎌", 55: "闘士武器", 56: "本",
}
WEAPON_TYPES = {4, 18, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 54, 55, 56}
EQUIP_TYPES = set(range(0, 34)) | {54, 55, 56}        # c_aItemEquipPlace が dEQUIP_WEAPON(0)..dEQUIP_RING(9)
CONSUMABLE_TYPES = set(range(34, 48)) | {51}          # スタック不可判定の対象（消費系）
LIMIT_ORDER = ["trade", "bank", "expiry", "quest", "nostack"]
# サイトに収録しないアイテム名の接尾辞（[D] = 決戦用特殊装備。決戦未実装・通常ドロップなしのため生成時に除外）
EXCLUDED_ITEM_SUFFIXES = ("[D]",)


def is_excluded_item_name(name: str) -> bool:
    n = name.rstrip()
    return any(n.endswith(suf) for suf in EXCLUDED_ITEM_SUFFIXES)

COLOR_TAG_RE = re.compile(r"<c:\w+>|<n>")
PLACEHOLDER_RE = re.compile(r"\[([+-]?)(\d+)\]")

# textdata.dat 内のテンプレート群マーカー
TEXT_MARKERS = {
    "357": bytes.fromhex("6501000000000000"),      # 効果説明テンプレート（GenerateData用）
    "175": bytes.fromhex("0000af00000000000000"),  # OP説明テンプレート（UniqueOP/オプション用）
    "29": bytes.fromhex("1d00000000000000"),       # その他（今回は未使用）
}
TEXT_BLOCK_SIZE = 260

# シナリオ復号（PacketCrypt）テーブル
AUC_DATA_TABLE = bytes.fromhex(
    "af7ef5e7ddf9beeeedbecfbe9fbb7be7e75ff5eef5eebef6edfa773fe79feb3f"
    "f3f3def377ddf3e77eeeeddde7f53feb3f3f7d77fad7ebedeee77eaf9fbbf3fc"
    "dedebede7ef99ff5bdfc7df9debddbde6ffce7afbd5f7d6f7b77bdf6dbaff6b7"
    "6fb7bbcf9f5ff57dfa7e7be7f5dd5fcf77ebdef55f6f779fafee7b6fcfddddbe"
    "fa9fcf7dcfbe7bfcf5dbdee7eef9f9ddf3def5cf6fcfdbbbfafcf9f6e7dbfcf3"
    "b7cf6fddd7f9bb7dbddd3f5fdef67ee7fabecfe7affabefaebbeafe7bedef93f"
    "f36fcf6fb7b7eef6cff39fdb7bd7ebed3fedf377af0000004000000048000000"
    "d45aae3f040000006f000000400000004900000045000000fdfe000009000000"
    "0800000064000000640000007b7db7bdafbb3f7ddbafeeb77e7ef67777bbe777"
    "9f7bf67df5f56f5fed7edef3f5f59fdef3fcebf95faff3d7fadd5fbbebe7d7d7"
    "f3d77b7df5ebbbf57eddfacfedfafaf6eef66f007b7db7bdafbb3f7ddbafeeb7"
    "7e7ef67777bbe7779f7bf67df5f56f5fed7edef3f5f59fdef3fcebf95faff3d7"
    "fadd5fbbebe7d7d7f3d77b7df5ebbbf57eddfacfedfafaf6eef66f00d0c07c00"
    "c0c07c00b4c07c00a8c07c00a0c07c0098c07c00a0317d00"
)
XOR_KEYS = bytes.fromhex(
    "0000000000000000000000000000000000000000000000000000000000000000"
    "0000000000000000000000000000000000000000000000000000000000000000"
    "000000000000003f5fb77de7cffa5fdbcfafdd7eebeeed7ede77cf7ed7eeb7bd"
    "6f9f7dbee7ed6fddeddbf3dbaf3fdbeed77ddd6f9f6faf7e5f3f7efa77befa9f"
    "e7e7bbddddede7ee9f7beeaf5fafbdbb7e6f7dcff39f9fb7ddd7ed7dbbdbbbdb"
    "9fedbbbbebdeafdb5ffa6fb7cfbedeafb7ddb7af6fdeebe76f3ff3faf3bbfc7e"
    "dd7ee77eb7beeefaf9b75f7bed3f7b6fb7d76ffc9f"
)
assert len(AUC_DATA_TABLE) == 440, len(AUC_DATA_TABLE)
assert len(XOR_KEYS) == 213, len(XOR_KEYS)
SCENARIO_DECODE_KEY = 2  # rawKey=1 相当


def log(msg: str):
    print(msg, flush=True)


# ============================================================================
# 1. 復号・item.dat 解析
# ============================================================================
def decode_scenario_buffer(data: bytes, decode_key: int = SCENARIO_DECODE_KEY) -> bytes:
    """PacketCrypt.DecodeScenarioBuffer の移植（対称 XOR ストリーム暗号）。"""
    if not data:
        return b""
    table_offset = ((decode_key * 9) << 3) - decode_key
    auc_len = len(AUC_DATA_TABLE)
    xor_len = len(XOR_KEYS)
    result = bytearray(len(data))
    enc_counter = 0
    for i, byte in enumerate(data):
        idx = enc_counter + table_offset
        endata = (AUC_DATA_TABLE[idx % auc_len] + XOR_KEYS[idx % xor_len]) & 0xFF
        result[i] = byte ^ endata
        enc_counter += 1
        if enc_counter >= 0x47:
            enc_counter = 0
    return bytes(result)


def extract_generate_data(block: bytes):
    """+150 の m_aValue[2][2]（値ペア2組）と +158 の GenerateData 4枠を抽出。

    GenerateData の各枠は effect(u16) + selector[4](u16)。
    selector は m_aValue のペア番号（0 または 1）を指し、テンプレートの
    プレースホルダは selector 経由でペアの値（min/max）を参照する。
    """
    pairs = [
        struct.unpack_from("<2H", block, 150),
        struct.unpack_from("<2H", block, 154),
    ]
    slots = []
    for i in range(4):
        base = 158 + i * 10
        eid, s0, s1, s2, s3 = struct.unpack_from("<5H", block, base)
        if eid == 0xFFFF:
            continue
        slots.append({"Slot": i + 1, "EffectID": eid, "Selectors": [s0, s1, s2, s3]})
    return pairs, slots


def compute_icon_badges(r: bytes):
    """アイコンバッジ判定（ゲームクライアントの表示仕様に準拠）。
    戻り値: (tl_anim, br_anim)  ※無しは None。
    itemtype.sad: 1=UNIQUE(U), 3=QUEST(Q), 4=DX, 5..17=EXTRA, 19=ULTIMATE
    """
    def u16(o): return struct.unpack_from("<H", r, o)[0]
    def u32(o): return struct.unpack_from("<I", r, o)[0]

    if u16(344):  # m_bIsExceptionItem → アイコンバッジ全非表示
        return None, None
    kind = u16(76)
    attr = u32(308)
    flags = u32(340)
    tl = None
    if kind != 50:  # 課金アイテムは左上バッジ無し
        if (u16(144) >> 2) != 9999:                 # isQuestItem()
            tl = 3
        elif (attr >> 26) & 1:                      # isExtraItem()
            grade = u16(334)
            if grade <= 12:
                tl = 5 + grade
        elif kind in EQUIP_TYPES and u16(198) != 0xFFFF:  # isUniqueItem() 相当
            tl = 1
    br = 19 if ((flags >> 7) & 1) else (4 if ((attr >> 24) & 1) else None)
    return tl, br


def parse_item_dat(path: Path):
    raw = path.read_bytes()
    if len(raw) < ITEM_HEADER_SIZE + ITEM_RECORD_SIZE:
        raise ValueError(f"item.dat が短すぎます: {path}")
    if raw[:2] != b"\x71\x4d":
        raise ValueError(
            "item.dat のヘッダが想定と違います（旧形式の /data/item.dat ではなく "
            "/data/scenario/red stone/item.dat を指定してください）"
        )
    payload = decode_scenario_buffer(raw[ITEM_HEADER_SIZE:], SCENARIO_DECODE_KEY)

    count = 0
    while (count + 1) * ITEM_RECORD_SIZE <= len(payload):
        idx = struct.unpack_from("<I", payload, count * ITEM_RECORD_SIZE)[0]
        if idx != count:
            break
        count += 1
    if count != EXPECTED_ITEM_COUNT:
        raise ValueError(f"アイテム件数が想定と違います: {count} (期待 {EXPECTED_ITEM_COUNT})")
    off_end = count * ITEM_RECORD_SIZE
    op_count, = struct.unpack_from("<I", payload, off_end)
    if op_count != OP_COUNT_AT_END_OF_ITEMS:
        raise ValueError(f"アイテム直後の値が想定と違います: {op_count} (期待 {OP_COUNT_AT_END_OF_ITEMS})")

    items = []
    for i in range(count):
        r = payload[i * ITEM_RECORD_SIZE:(i + 1) * ITEM_RECORD_SIZE]

        def u16(off):
            return struct.unpack_from("<H", r, off)[0]

        def u32(off):
            return struct.unpack_from("<I", r, off)[0]

        name = r[4:68].split(b"\x00")[0].decode(ITEM_ENCODING, errors="replace")
        name = COLOR_TAG_RE.sub("", name).strip()
        type_id = u16(76)

        gender_byte = r[356]
        male_ok = bool(gender_byte & 0x10)
        female_ok = bool(gender_byte & 0x20)
        gender = "male" if (male_ok and not female_ok) else ("female" if (female_ok and not male_ok) else "")
        job_mask = r[358:362]
        job_bits = [k for k in range(len(JOBS19)) if (job_mask[k // 8] >> (k % 8)) & 1]
        usable_jobs, req_lines = resolve_jobs(job_bits, male_ok, female_ok)

        if type_id == 0:  # Type=0 のみ Low/High の並びが入れ替わる
            low_ap, high_ap = u16(110), u16(108)
        else:
            low_ap, high_ap = u16(108), u16(110)

        generate_pairs, generate_slots = extract_generate_data(r)
        ops = []
        for j in range(6):
            base = 198 + j * 18
            ops.append({
                "EffectID": u16(base),
                "Values": list(struct.unpack_from("<8h", r, base + 2)),
            })

        attr = u32(308)
        flags340 = u32(340)
        stack = u16(146)
        limits = []
        if (attr >> 14) & 1:
            limits.append("trade")
        if (attr >> 12) & 1:
            limits.append("bank")
        if u16(312) > 1999:
            limits.append("expiry")
        if (u16(144) >> 2) != 9999:
            limits.append("quest")
        if type_id in CONSUMABLE_TYPES and stack == 1:
            limits.append("nostack")
        tl, br = compute_icon_badges(r)

        items.append({
            "Index": i,
            "Name": name,
            "Type": type_id,
            "job_bits": job_bits,
            "gender_byte": gender_byte,
            "male": male_ok,
            "female": female_ok,
            "gender": gender,
            "usable_jobs": usable_jobs,
            "requirements": req_lines,
            "OwnerGuild": r[54:72].split(b"\x00")[0].decode(ITEM_ENCODING, errors="replace").strip(),
            "CommentAddress": u32(72),
            "EnableJob": r[78:96].hex().upper(),
            "BasePrice": u32(96),
            "SellingType": u16(100),
            "AttackRange": u16(102),
            "DamageRange": u16(104),
            "AttackSpeed_raw": u16(106),
            "LowAP": low_ap,
            "HighAP": high_ap,
            "Durable": u16(112),
            "EquipUseLimitValue": u16(114),
            "EquipUseLimitContents": u16(116),
            "EquipUseLimitMethod": u16(118),
            "RequiredLevel": u16(120),
            "RequiredStatus": list(struct.unpack_from("<7H", r, 122)),
            "Shape": u16(136),
            "ImageShapesIndex": u16(138),
            "FieldShape": u16(140),
            "EquippedShape": u16(142),
            "StackableNum": stack,
            "DropLevel": u16(148),
            "DropCoefficient": u16(330),
            "PriceValue": u16(306),
            "ExpireYear": u16(312),
            "ExpireMonth": u16(314),
            "ExpireDay": u16(316),
            "ExpireHour": u16(318),
            "EnchantMinChance": u16(320),
            "EnchantMaxChance": u16(322),
            "EnchantLimitPrefixDiscernmentCode": u16(324),
            "PaletteIndex": u16(326),
            "BoostDurability": u16(328),
            "BaseItem": u16(332),
            "PremiumLevel": u16(336),
            "IsIDPublicItem": u16(338),
            "PremiumItemLevelForWithdraw": u16(348),
            "CompulsionColorizeEffect": r[350],
            "CoolTimeIndex": r[351],
            "CoolTimeSecond": u16(352),
            "NextEternalItemSerial": u16(354),
            "JobMask": u32(358),
            "UpgradePenaltyItemSerial": u16(362),
            "MoveFieldSerial": u16(368),
            "RequireMaxLevel": u16(370),
            "generate_pairs": [list(pair) for pair in generate_pairs],
            "generate_slots": generate_slots,
            "unique_ops": ops,
            "ExtraGrade": u16(334),
            "Attr": attr,
            "Flags340": flags340,
            "GenderWord": u16(356),
            "UpgradeWordA": u16(364),
            "UpgradeWordB": u16(366),
            "GvgWord": u16(374),
            "QuestRaw": u16(144),
            "WearLimit": (flags340 >> 25) & 7,
            "ExceptionItem": bool(u16(344)),
            "ItemEffect": u16(372),
            "Shura": u16(372) == 616,
            "limits": limits,
            "icon_badges": {"tl": tl, "br": br},
        })
    return items, raw


def parse_op_records(raw: bytes, templates: dict):
    """アイテム直後の OP レコード 639件（160B、レコード単位で key2 復号）を解析する。"""
    start = ITEM_HEADER_SIZE + EXPECTED_ITEM_COUNT * ITEM_RECORD_SIZE + 4
    need = start + OP_COUNT_AT_END_OF_ITEMS * OP_RECORD_SIZE
    if need > len(raw):
        raise ValueError("item.dat に OP レコード領域がありません")
    g175 = templates["175"]
    ops = []
    for i in range(OP_COUNT_AT_END_OF_ITEMS):
        d = decode_scenario_buffer(raw[start + i * OP_RECORD_SIZE: start + (i + 1) * OP_RECORD_SIZE], SCENARIO_DECODE_KEY)
        op_id, code, typ = struct.unpack_from("<3H", d, 0)
        vals5 = tuple(struct.unpack_from("<5H", d, 6))
        if op_id != i:
            raise ValueError(f"OP レコード ID が連番ではありません: index={i} id={op_id}")
        name = d[16:36].split(b"\x00")[0].decode(ITEM_ENCODING, errors="replace").strip()
        name2 = d[36:56].split(b"\x00")[0].decode(ITEM_ENCODING, errors="replace").strip()
        req_lv, = struct.unpack_from("<H", d, 56)
        price, = struct.unpack_from("<H", d, 60)
        tmpl = g175.get(typ, "")
        effect = format_op_effect(tmpl, vals5, typ)
        ops.append({
            "id": op_id,
            "name": name or name2,
            "code": code,
            "type": typ,
            "values": list(vals5),
            "effect": effect,
            "typeText": typ,
            "tmpl": tmpl,
            "reqLv": req_lv,
            "price": price,
        })
    return ops


def resolve_jobs(job_bits, male_ok, female_ok):
    """19職ビットマスク (+358..361) と GenderByte (+356) から
    使用可能職業リストと表示用 requirements 行を作る。"""
    names = [j[0] for j in JOBS19]
    genders = [j[1] for j in JOBS19]
    male_jobs = [k for k in range(len(JOBS19)) if genders[k] == 0]
    female_jobs = [k for k in range(len(JOBS19)) if genders[k] == 1]

    if len(job_bits) == len(JOBS19):
        if male_ok and not female_ok:
            return male_jobs, ["男性キャラ専用アイテム"]
        if female_ok and not male_ok:
            return female_jobs, ["女性キャラ専用アイテム"]
        return list(range(len(JOBS19))), []

    enabled = [
        k for k in job_bits
        if (genders[k] == 0 and male_ok) or (genders[k] == 1 and female_ok)
    ]
    if not job_bits:
        if male_ok and not female_ok:
            return male_jobs, ["男性キャラ専用アイテム"]
        if female_ok and not male_ok:
            return female_jobs, ["女性キャラ専用アイテム"]
        if male_ok and female_ok:
            return list(range(len(JOBS19))), []
        return [], []
    return enabled, [names[k] for k in enabled]


# ============================================================================
# 2. textdata.dat からテンプレート抽出
# ============================================================================
def parse_textdata(path: Path):
    t = path.read_bytes()
    positions = {}
    for key, marker in TEXT_MARKERS.items():
        pos = t.find(marker)
        if pos < 0:
            raise ValueError(f"textdata.dat にテンプレート群 {key} のマーカーが見つかりません")
        positions[key] = pos
    if not (positions["357"] < positions["175"] < positions["29"]):
        raise ValueError("textdata.dat のテンプレート群の並びが想定と違います")

    def read_group(start, end):
        out = {}
        p = start
        while p + 4 <= end:
            block = t[p:min(p + TEXT_BLOCK_SIZE, end)]
            if len(block) < 4:
                break
            bid, = struct.unpack_from("<I", block, 0)
            s = block[4:].split(b"\x00")[0].decode(ITEM_ENCODING, errors="replace")
            out[bid] = s
            p += TEXT_BLOCK_SIZE
        return out

    group357 = read_group(positions["357"] + 4, positions["175"])
    group175 = read_group(positions["175"] + 6, positions["29"])
    group29 = read_group(positions["29"] + 4, positions["29"] + 4 + 30 * TEXT_BLOCK_SIZE)
    for gid, grp, expect in (("357", group357, 357), ("175", group175, 175)):
        if len(grp) != expect or sorted(grp.keys()) != list(range(expect)):
            raise ValueError(f"テンプレート群 {gid} の件数が想定と違います: {len(grp)} (期待 {expect})")

    def clean(s):
        return COLOR_TAG_RE.sub("", s).replace("～", "~")

    return {
        "357": {k: clean(v) for k, v in group357.items()},
        "175": {k: clean(v) for k, v in group175.items()},
        "29": {k: clean(v) for k, v in group29.items()},
    }


# ============================================================================
# 3. 説明文・表示データ生成
# ============================================================================
_GEN_NUM_START_RE = re.compile(r"[0-9-]")
_GEN_NUM_RE = re.compile(r"-?\d+")
_UNI_DIGIT_OR_MINUS_RE = re.compile(r"[0-9-]")
_UNI_NUM_RUN_RE = re.compile(r"[0-9-]+")


def _signed16(x):
    x = int(x)
    return x - 0x10000 if x >= 0x8000 else x


def _cleanup_effect_text(s: str) -> str:
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\+\s*-", "-", s)
    s = re.sub(r"\s+([、。，．,])", r"\1", s)
    # 数値と単位の間の空白を全角スペースにして「+4 1秒」の誤読を防ぐ
    s = re.sub(r"(?<=\d) (?=\d+[^\d\s])", "\u3000", s)
    return s.strip()


def _gen_trunc_div(a: int, b: int) -> int:
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q


def _gen_range_op(a, b, op: str):
    def apply(x, y):
        if op == "*":
            return x * y
        if op in ("+", "-"):
            # クライアント実装に合わせ、'-' でも加算する
            return x + y
        if op == "/":
            return x if y == 0 else _gen_trunc_div(x, y)
        return x
    vals = [apply(x, y) for x in a for y in b]
    return min(vals), max(vals)


def _gen_formula(code: int, order: int, lo: int, hi: int):
    """GenerateData 効果コード 0x150〜0x15E のプレースホルダ順ごとの値変換。"""
    def f(v: int) -> int:
        if code == 0x150:
            if order == 0:
                return int(v * 0.5 + 1.0)
            if order == 1:
                return v + 20
        elif code == 0x151:
            if order == 0:
                return int(8.0 - v * 0.1)
            if order == 1:
                return v * 3
        elif code == 0x152:
            if order == 0:
                return v + 5
        elif code == 0x153:
            if order == 1:
                return v * 200 + 100
        elif code == 0x154:
            if order == 0:
                return v * 2 + 10
        elif code == 0x155:
            if order == 0:
                return int(v * 0.3 + 3.0)
        elif code == 0x156:
            if order == 0:
                return v * 10
            if order == 1:
                return v + 1
        elif code == 0x157:
            if order == 0:
                return v * 50 + 100
        elif code == 0x158:
            if order == 0:
                return v + 5
            if order == 1:
                return v * 2 + 10
        elif code in (0x15D, 0x15E):
            if order in (0, 1):
                return v * 100
        return v
    return f(lo), f(hi)


def format_generate_text(template, selectors, pairs, code: int = 0):
    """GenerateData のテンプレートを selector と値ペアから整形する。

    プレースホルダ k は selectors[k] が指すペア（0/1）の (min, max) を使う。
    selector が 2 以上、プレースホルダ番号が 4 以上、数字がない場合は
    クライアントと同様に生成を中断して None を返す。
    """
    if not template:
        return ""
    vals = [
        (min(_signed16(a), _signed16(b)), max(_signed16(a), _signed16(b)))
        for a, b in pairs
    ]
    sel_list = [int(s) for s in selectors]
    out = []
    s = template
    n = len(s)
    pos = 0
    order = 0
    while pos < n:
        j = s.find("[", pos)
        if j < 0:
            out.append(s[pos:])
            break
        if j > pos:
            out.append(s[pos:j])
        k = j + 1
        plus = False
        minus = False
        if k < n and s[k] == "+":
            plus = True
            k += 1
        if k < n and s[k] == "-":
            minus = True
            k += 1
        if k < n and s[k] == "*":
            k += 1
        if k < n and s[k] == "(":
            k += 1
            m1 = _GEN_NUM_START_RE.search(s, k)
            if m1 is None:
                return None
            mm1 = _GEN_NUM_RE.match(s, m1.start())
            if mm1 is None or mm1.group(0).startswith("-"):
                return None
            ia = int(mm1.group(0))
            if ia > 3:
                return None
            k = mm1.end()
            sel_a = sel_list[ia] if ia < len(sel_list) else 0xFFFF
            if sel_a >= 2:
                return None
            a_range = vals[sel_a] if sel_a < len(vals) else (0, 0)
            op = s[k] if k < n else ""
            if k < n:
                k += 1
            m2 = _GEN_NUM_START_RE.search(s, k)
            if m2 is None:
                return None
            mm2 = _GEN_NUM_RE.match(s, m2.start())
            if mm2 is None or mm2.group(0).startswith("-"):
                return None
            ib = int(mm2.group(0))
            if ib > 3:
                return None
            k = mm2.end()
            sel_b = sel_list[ib] if ib < len(sel_list) else 0xFFFF
            if sel_b >= 2:
                return None
            b_range = vals[sel_b] if sel_b < len(vals) else (0, 0)
            value = _gen_range_op(a_range, b_range, op)
            close_p = s.find(")", k)
            k = n if close_p < 0 else close_p + 1
        else:
            m1 = _GEN_NUM_START_RE.search(s, k)
            if m1 is None:
                return None
            mm1 = _GEN_NUM_RE.match(s, m1.start())
            if mm1 is None or mm1.group(0).startswith("-"):
                return None
            idx = int(mm1.group(0))
            if idx > 3:
                return None
            k = mm1.end()
            sel = sel_list[idx] if idx < len(sel_list) else 0xFFFF
            if sel >= 2:
                return None
            value = vals[sel] if sel < len(vals) else (0, 0)
        close = s.find("]", k)
        if close < 0:
            suffix = s[k:]
            k = n
        else:
            suffix = s[k:close]
            k = close + 1
        suffix_out = "％" if ("%" in suffix or "％" in suffix) else ""
        lo, hi = value
        if minus:
            lo, hi = -hi, -lo
        lo, hi = _gen_formula(code, order, lo, hi)
        if lo == hi:
            text = ("+%d" % lo) if (plus and lo > 0) else ("%d" % lo)
        elif plus and lo > 0:
            text = "+%d~%d" % (lo, hi)
        else:
            text = "%d~%d" % (lo, hi)
        out.append(text + suffix_out)
        order += 1
        pos = k
    return _cleanup_effect_text("".join(out))


def format_unique_text(template, values, code: int):
    """ユニークオプションのテンプレートを符号付き値から整形する。

    プレースホルダ番号は数字まで読み飛ばして解釈する。0〜7 以外や数字が
    ない場合は生成を中断して None を返す。値は 0 でも省略しない。
    効果コード 42 は値に +50 する。
    """
    if not template:
        return ""
    out = []
    s = template
    n = len(s)
    pos = 0
    while pos < n:
        j = s.find("[", pos)
        if j < 0:
            out.append(s[pos:])
            break
        out.append(s[pos:j])
        k = j + 1
        plus = False
        minus = False
        if k < n and s[k] == "+":
            plus = True
            k += 1
        if k < n and s[k] == "-":
            minus = True
            k += 1
        m = _UNI_DIGIT_OR_MINUS_RE.search(s, k)
        if m is None:
            return None
        run = _UNI_NUM_RUN_RE.match(s, m.start())
        mm = re.match(r"(-?)(\d+)", run.group(0)) if run else None
        if mm is None or mm.group(1) == "-":
            return None
        idx = int(mm.group(2))
        if idx > 7:
            return None
        k = run.end()
        close = s.find("]", k)
        if close < 0:
            suffix = s[k:]
            k = n
        else:
            suffix = s[k:close]
            k = close + 1
        suffix_out = "％" if ("%" in suffix or suffix == "％") else ""
        v = int(values[idx]) if idx < len(values) else 0
        if code == 42:
            v += 50
        if minus:
            v = -v
        if plus and v >= 1:
            out.append("+%d%s" % (v, suffix_out))
        else:
            out.append("%d%s" % (v, suffix_out))
        pos = k
    return _cleanup_effect_text("".join(out))


def format_op_effect(template: str, vals5, typ=None):
    """OP レコードの 5 値（v1,v2,v3,v4 は 2 組の範囲、v5 は単値）をテンプレートへ埋める。
    範囲は常に 'min~max' 表記。
    type=103（[1]系列 職業）の [1] だけは範囲ではなく系列番号なので単値で埋める。"""
    if not template:
        return ""
    v1, v2, v3, v4, v5 = vals5

    def rng(a, b):
        if a > b:
            a, b = b, a
        return f"{a}~{b}"

    second = str(v3) if typ == 103 else rng(v3, v4)
    values = [rng(v1, v2), second, v5, 0, 0]

    def repl(m):
        sign, idx = m.group(1), int(m.group(2))
        if idx >= len(values):
            return ""
        v = values[idx]
        if isinstance(v, int) and v == 0xFFFF:
            return ""
        s = str(v)
        if sign == "+":
            return s if s.startswith("-") else "+" + s
        if sign == "-":
            return s if s.startswith("-") else "-" + s
        return s

    return PLACEHOLDER_RE.sub(repl, template).strip()


def format_generate_slot_text(slot, pairs, templates):
    eid = slot["EffectID"]
    if eid == 0xFFFF:
        return None
    tmpl = templates["357"].get(eid)
    if not tmpl:
        return "防御力" if eid == 0 else f"効果コード {eid}"
    txt = format_generate_text(tmpl, slot["Selectors"], pairs, code=eid)
    if txt is None:
        return None
    txt = txt.strip()
    return txt or None


def render_effect_texts(item, templates):
    pairs = item["generate_pairs"]
    out = []
    for slot in item["generate_slots"]:
        txt = format_generate_slot_text(slot, pairs, templates)
        if txt:
            out.append(txt)
    return out


def format_op_slot_text(eid, vals, templates):
    if eid == 0xFFFF:
        return None
    # 職業別スキルレベル（effect 103）は「職業名 スキルレベル +N」で表示する
    if eid == 103 and len(vals) >= 2 and 0 <= vals[1] < len(JOBS19):
        return f"{JOBS19[vals[1]][0]} スキルレベル +{vals[0]}"
    tmpl = templates["175"].get(eid)
    if not tmpl:
        return f"効果コード {eid}"
    txt = format_unique_text(tmpl, vals, eid)
    if txt is None:
        return None
    txt = txt.strip()
    return txt or None


def render_op_texts(item, templates):
    out = []
    for uo in item["unique_ops"]:
        txt = format_op_slot_text(uo["EffectID"], uo["Values"], templates)
        if txt:
            out.append(txt)
    return out


def build_dev_detail(item, templates):
    """開発者モードの詳細モーダル用データ（通常表示では見えない生値を含む）。"""
    pairs = item["generate_pairs"]
    gen = []
    for slot in item["generate_slots"]:
        txt = format_generate_slot_text(slot, pairs, templates)
        gen.append([slot["Slot"], slot["EffectID"], slot["Selectors"], txt])
    ops = []
    for i, uo in enumerate(item["unique_ops"]):
        eid = uo["EffectID"]
        if eid == 0xFFFF:
            continue
        txt = format_op_slot_text(eid, uo["Values"], templates)
        ops.append([i + 1, eid, uo["Values"], txt])
    return {
        "pairs": pairs,
        "gen": gen,
        "ops": ops,
        "f": {
            "ownerGuild": item["OwnerGuild"],
            "commentAddress": item["CommentAddress"],
            "enableJob": item["EnableJob"],
            "jobMask": item["JobMask"],
            "lowAP": item["LowAP"],
            "highAP": item["HighAP"],
            "attackSpeed": item["AttackSpeed_raw"],
            "attackRange": item["AttackRange"],
            "damageRange": item["DamageRange"],
            "sellingType": item["SellingType"],
            "priceValue": item["PriceValue"],
            "extraGrade": item["ExtraGrade"],
            "itemEffect": item["ItemEffect"],
            "baseItem": item["BaseItem"],
            "attr": item["Attr"],
            "flags": item["Flags340"],
            "genderWord": item["GenderWord"],
            "upgradeA": item["UpgradeWordA"],
            "upgradeB": item["UpgradeWordB"],
            "gvgWord": item["GvgWord"],
            "questRaw": item["QuestRaw"],
            "genderByte": item["gender_byte"],
            "reqStatus": item["RequiredStatus"],
            "requireAllignment": item["Shape"],
            "iconShape": item["ImageShapesIndex"],
            "fieldShape": item["FieldShape"],
            "equippedShape": item["EquippedShape"],
            "expireYear": item["ExpireYear"],
            "expireMonth": item["ExpireMonth"],
            "expireDay": item["ExpireDay"],
            "expireHour": item["ExpireHour"],
            "enchantMinChance": item["EnchantMinChance"],
            "enchantMaxChance": item["EnchantMaxChance"],
            "enchantLimitPrefixCode": item["EnchantLimitPrefixDiscernmentCode"],
            "paletteIndex": item["PaletteIndex"],
            "boostDurability": item["BoostDurability"],
            "premiumLevel": item["PremiumLevel"],
            "isIdPublicItem": item["IsIDPublicItem"],
            "premiumItemLevelForWithdraw": item["PremiumItemLevelForWithdraw"],
            "compulsionColorize": item["CompulsionColorizeEffect"],
            "coolTimeIndex": item["CoolTimeIndex"],
            "coolTimeSecond": item["CoolTimeSecond"],
            "nextEternalItemSerial": item["NextEternalItemSerial"],
            "upgradePenaltyItemSerial": item["UpgradePenaltyItemSerial"],
            "moveFieldSerial": item["MoveFieldSerial"],
            "requireMaxLevel": item["RequireMaxLevel"],
            "equipUseLimitValue": item["EquipUseLimitValue"],
            "equipUseLimitContents": item["EquipUseLimitContents"],
            "equipUseLimitMethod": item["EquipUseLimitMethod"],
        },
    }


_JOB_NAME_SET = {name for name, _ in JOBS19}


def format_jobs_text(requirements):
    """着用可能職業を1行にまとめる。全職の一部だけ除外なら「全職業（…を除く）」。"""
    if not requirements:
        return "全職業"
    job_names = [x for x in requirements if x in _JOB_NAME_SET]
    if len(job_names) == len(requirements):
        missing = [name for name, _ in JOBS19 if name not in job_names]
        if len(missing) <= 5:
            return "全職業（" + "・".join(missing) + "を除く）"
        return "、".join(job_names)
    return " / ".join(requirements)


def _bullet_block(txt: str):
    lines = []
    for n, line in enumerate(txt.split("\n")):
        line = line.strip()
        if not line:
            continue
        if n == 0 and not line.startswith("- "):
            line = f"- {line}"
        lines.append(line)
    return lines


def build_site_item(item, templates):
    """サイト埋め込み用の 1 アイテムデータを作る。"""
    t = item["Type"]
    type_name = TYPE_MAP.get(t, str(t))

    # --- 基本情報（ゲーム内ツールチップ準拠）---
    basic = [f"- {type_name}"]

    def valid(v):
        return v not in (0, 0xFFFF)

    low, high, speed, rng = item["LowAP"], item["HighAP"], item["AttackSpeed_raw"], item["AttackRange"]
    low_ok, high_ok, speed_ok, range_ok = valid(low), valid(high), valid(speed), valid(rng)
    if low_ok or high_ok or speed_ok or range_ok:
        atk = ""
        if low_ok and high_ok:
            atk = f"{min(low, high)}~{max(low, high)}" if low != high else str(low)
        elif low_ok:
            atk = str(low)
        elif high_ok:
            atk = str(high)
        if speed_ok:
            sec = f"{speed / 100.0:.2f} 秒"
            if atk:
                basic.append(f"- 攻撃力 {atk} ({sec})")
            else:
                basic.append(f"- 攻撃力 ({sec})")
        elif atk:
            basic.append(f"- 攻撃力 {atk}")
        if range_ok:
            basic.append(f"- 射程 {rng}")

    for txt in render_effect_texts(item, templates):
        basic.extend(_bullet_block(txt))
    for txt in render_op_texts(item, templates):
        basic.extend(_bullet_block(txt))
    if item.get("WearLimit"):
        basic.append(f"- 装備数制限(0/{item['WearLimit']})")

    # --- 要求能力値 ---
    req = []
    if item["RequiredLevel"] != 0:
        req.append(f"- レベル {item['RequiredLevel']}")
    for label, val in zip(REQ_LABELS, item["RequiredStatus"]):
        if val != 0:
            req.append(f"- {label} {val}")

    # --- 着用可能な職業 ---
    job_lines = [f"- {format_jobs_text(item['requirements'])}"]

    # --- 補足情報（サイト独自）---
    supp = []
    if item["BasePrice"]:
        supp.append(f"- 価格: {item['BasePrice']:,} G")
    if item["StackableNum"] > 1:
        supp.append(f"- スタック上限 {item['StackableNum']}")

    return {
        "id": item["Index"],
        "name": item["Name"],
        "type": t,
        "typeName": type_name,
        "gender": item["gender"],
        "reqLv": item["RequiredLevel"],
        "dropLv": item["DropLevel"],
        "dropCoef": item["DropCoefficient"],
        "price": item["BasePrice"],
        "stack": item["StackableNum"],
        "durable": item["Durable"],
        "jobs": item["usable_jobs"],
        "jobsAll": (not item["job_bits"]) or (len(item["job_bits"]) == len(JOBS19)),
        "basic": basic,
        "req": req,
        "jobsLines": job_lines,
        "supp": supp,
        "limits": item["limits"],
        "tl": item["icon_badges"]["tl"],
        "br": item["icon_badges"]["br"],
        "shura": bool(item.get("Shura")),
        "wearLimit": item.get("WearLimit", 0),
        "exception": bool(item.get("ExceptionItem")),
    }


# ============================================================================
# 4. itemtype.sad（16bpp）→ アイコンバッジのスプライトシート
# ============================================================================
def _u16(b, o): return struct.unpack_from("<H", b, o)[0]
def _i16(b, o): return struct.unpack_from("<h", b, o)[0]
def _u32(b, o): return struct.unpack_from("<I", b, o)[0]
def _i32(b, o): return struct.unpack_from("<i", b, o)[0]


def parse_itemtype_sad(sad: bytes):
    """itemtype.sad（サイズフィールド無し body）を読み、各アニメのフレーム PIL Image を返す。"""
    if Image is None:
        raise RuntimeError("Pillow が必要です")
    buf = struct.pack("<I", len(sad) + 4) + sad  # 先頭にサイズフィールドを補って読み込む
    L = len(buf)
    if _u32(buf, 0) != L:
        raise ValueError("itemtype.sad のサイズが不正です")
    raw_bpp = buf[0x3F]
    is16 = raw_bpp in (16, 1)
    unit = 2 if is16 else 1
    anm_count = buf[0x36]
    image_count = _u16(buf, 0x38)
    p = 0x40
    palette = []
    if not is16:
        palette = [_u16(buf, p + i * 2) for i in range(256)]
        p += 512

    def read_offsets():
        nonlocal p
        offs = []
        prev = -1
        for i in range(image_count + 1):
            val = _u32(buf, p + i * 4)
            if val < prev:
                raise ValueError("itemtype.sad のオフセット表が単調ではありません")
            offs.append(val)
            prev = val
        p += (image_count + 1) * 4
        return offs

    body_offsets = read_offsets()
    body_base = p
    if body_base + body_offsets[image_count] * unit > L:
        raise ValueError("itemtype.sad の body が範囲外です")
    p += body_offsets[image_count] * unit

    # JP alpha レイヤー（buffer0 & 1）
    if buf[0x34] & 1:
        back = p
        if p + (image_count + 1) * 4 <= L:
            cand = []
            prev = -1
            ok = True
            for i in range(image_count + 1):
                val = _u32(buf, p + i * 4)
                if i > 0 and val < prev:
                    ok = False
                    break
                cand.append(val)
                prev = val
            if ok:
                p_after = p + (image_count + 1) * 4
                isize = cand[-1] * unit
                if isize > 0 and p_after + isize <= L:
                    p = p_after + isize
                else:
                    p = back
            else:
                p = back

    if buf[0x3D]:  # shadow
        soffs = read_offsets()
        p += soffs[image_count]
    if buf[0x3C]:  # outline / layer
        loffs = read_offsets()
        p += loffs[image_count]
    else:
        if p + image_count * 4 + 4 <= L:
            lsize = _u32(buf, p + image_count * 4)
            after = p + image_count * 4 + 4
            p = after + lsize if after + lsize <= L else after

    if p + 60 > L:
        raise ValueError("itemtype.sad のアニメーションヘッダが不足しています")
    p += 60  # 共通アニメーションヘッダ

    anims = []
    for ai in range(anm_count):
        fc = _i32(buf, p)
        p += 4
        a = {"index": ai, "frameCount": max(fc, 0), "directCount": 0, "fps": 12, "sprite": []}
        if fc <= 0:
            anims.append(a)
            continue
        h = p
        direct_count = _i32(buf, h + 4)
        fps = _i32(buf, h + 12)
        has_release = _i32(buf, h + 20)
        has_refit = _i32(buf, h + 24)
        if not (1 <= direct_count <= 64):
            raise ValueError(f"itemtype.sad ANM#{ai} DirectCount が不正: {direct_count}")
        p += 32
        p += fc                                    # isEvent
        sn = direct_count * fc
        sprite = [_u16(buf, p + j * 2) for j in range(sn)]
        p += sn * 2
        p += sn                                    # backFrame
        if has_release:
            p += direct_count * 4
        if has_refit:
            p += sn * 4
        a.update({"frameCount": fc, "directCount": direct_count, "fps": fps or 12, "sprite": sprite})
        anims.append(a)

    cache = {}

    def decode_sprite(idx):
        if idx in cache:
            return cache[idx]
        st = body_base + body_offsets[idx] * unit
        en = body_base + body_offsets[idx + 1] * unit
        if st == en or en - st == 4:
            cache[idx] = None
            return None
        w, h = _u16(buf, st), _u16(buf, st + 2)
        if w == 0 or h == 0:
            cache[idx] = None
            return None
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        px = im.load()
        q = st + 8
        if unit == 2:
            for y in range(h):
                spans = _u16(buf, q)
                q += 2
                x = 0
                for _ in range(spans):
                    skip, cnt = _u16(buf, q), _u16(buf, q + 2)
                    q += 4
                    x += skip
                    for _ in range(cnt):
                        c = _u16(buf, q)
                        q += 2
                        if 0 <= x < w:
                            r, g, b = (c >> 10) & 31, (c >> 5) & 31, c & 31
                            px[x, y] = ((r << 3) | (r >> 2), (g << 3) | (g >> 2), (b << 3) | (b >> 2), 255)
                        x += 1
        else:
            for y in range(h):
                spans = buf[q]
                q += 1
                x = 0
                for _ in range(spans):
                    skip, cnt = buf[q], buf[q + 1]
                    q += 2
                    x += skip
                    for _ in range(cnt):
                        pi = buf[q]
                        q += 1
                        c = palette[pi] if pi < len(palette) else 0
                        if 0 <= x < w:
                            r, g, b = (c >> 10) & 31, (c >> 5) & 31, c & 31
                            px[x, y] = ((r << 3) | (r >> 2), (g << 3) | (g >> 2), (b << 3) | (b >> 2), 255)
                        x += 1
        cache[idx] = im
        return im

    for a in anims:
        fc = a["frameCount"]
        frames = []
        for f in range(fc):
            s = a["sprite"][f] if f < len(a["sprite"]) else 0xFFFF
            frames.append(None if s == 0xFFFF else decode_sprite(s))
        a["frames"] = frames
    return anims


def build_badges(sad_path: Path):
    """各アニメの 21 フレームを横並びスプライトシート PNG (data URI) にする。"""
    anims = parse_itemtype_sad(sad_path.read_bytes())
    badges = {}
    for a in anims:
        frames = a["frames"]
        if not frames or any(f is None for f in frames):
            continue
        w = max(f.size[0] for f in frames)
        h = max(f.size[1] for f in frames)
        n = len(frames)
        sheet = Image.new("RGBA", (w * n, h), (0, 0, 0, 0))
        for i, fr in enumerate(frames):
            sheet.paste(fr, (i * w, 0))
        b = io.BytesIO()
        sheet.save(b, format="PNG", optimize=True)
        badges[str(a["index"])] = {
            "w": w, "h": h, "frames": n, "fps": a["fps"] or 12,
            "src": "data:image/png;base64," + base64.b64encode(b.getvalue()).decode("ascii"),
        }
    return badges


def build_badge_css(badges: dict):
    lines = []
    for k, b in badges.items():
        dur = b["frames"] / float(b["fps"] or 12)
        lines.append(
            ".badge-a%s{width:%dpx;height:%dpx;background-image:url(%s);animation:badgeAnim%s %.4fs steps(%d) infinite;}"
            % (k, b["w"], b["h"], b["src"], k, dur, b["frames"])
        )
        lines.append(
            "@keyframes badgeAnim%s{from{background-position:0 0;}to{background-position:-%dpx 0;}}"
            % (k, b["w"] * b["frames"])
        )
    return "\n".join(lines)


# ============================================================================
# 5. iconitem.smi からアイコン抽出
# ============================================================================
def parse_smi_icon(smi: bytes, shape_index: int):
    """iconitem.smi の shape_index 番目（34x34 または 35x35, RGB555）を PNG bytes で返す。"""
    if shape_index < 0 or shape_index == 0xFFFF:
        return None
    count, = struct.unpack_from("<I", smi, 58)
    if shape_index >= count:
        return None
    offsets_start = 66
    data_base = offsets_start + count * 4

    def off(k):
        return struct.unpack_from("<I", smi, offsets_start + k * 4)[0]

    start_word = 0 if shape_index == 0 else off(shape_index - 1)
    end_word = off(shape_index)
    start = data_base + start_word * 2
    size = (end_word - start_word) * 2
    if size < 4 or start + 4 > len(smi):
        return None
    w, h = struct.unpack_from("<HH", smi, start)
    if not (1 <= w <= 64 and 1 <= h <= 64) or size < 4 + w * h * 2:
        return None
    words = struct.unpack_from("<%dH" % (w * h), smi, start + 4)
    im = Image.new("RGB", (w, h))
    px = im.load()
    for y in range(h):
        row = y * w
        for x in range(w):
            v = words[row + x]
            r, g, b = (v >> 10) & 31, (v >> 5) & 31, v & 31
            px[x, y] = ((r << 3) | (r >> 2), (g << 3) | (g >> 2), (b << 3) | (b >> 2))
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def build_icons(items, smi_path: Path):
    icon_map = {}
    icon_base64 = {}
    if Image is None:
        log("      [注意] Pillow が無いためアイコンは埋め込みません")
        return icon_map, icon_base64, 0
    smi = smi_path.read_bytes()
    missing = set()
    for it in items:
        shape = it["ImageShapesIndex"]
        if shape == 0xFFFF:  # アイコン未設定
            continue
        icon_map[str(it["Index"])] = shape
        if shape in icon_base64:
            continue
        png = parse_smi_icon(smi, shape)
        if png is None:
            missing.add(shape)
            continue
        icon_base64[shape] = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    return icon_map, icon_base64, len(missing)


# ============================================================================
# 6. HTML 出力
# ============================================================================
def js_json(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def generate(item_dat: Path, textdata: Path, smi: Path, itemtype: Path, template: Path, out: Path, debug_json: bool = False):
    t0 = time.time()
    log(f"[1/6] item.dat 復号・解析: {item_dat}")
    all_items, raw_item = parse_item_dat(item_dat)
    items = [it for it in all_items if not is_excluded_item_name(it["Name"])]
    excluded_count = len(all_items) - len(items)
    item_sha = hashlib.sha256(raw_item).hexdigest()
    log(f"      アイテム {len(items)} 件（生データ {len(all_items)} 件 / 除外 {excluded_count} 件） / sha256={item_sha[:16]}…")

    log(f"[2/6] textdata.dat 解析: {textdata}")
    templates = parse_textdata(textdata)
    log(f"      テンプレート: 効果={len(templates['357'])}件 / OP={len(templates['175'])}件 / その他={len(templates['29'])}件")

    log("[3/6] 表示データ生成（アイテム + OPレコード）")
    site_items = [build_site_item(it, templates) for it in items]
    dev_items = {str(it["Index"]): build_dev_detail(it, templates) for it in items}
    ops = parse_op_records(raw_item, templates)
    log(f"      アイテム {len(site_items)} 件 / オプション {len(ops)} 件")

    log("[4/6] アイコンバッジ生成（itemtype.sad）")
    badges = build_badges(itemtype)
    badge_css = build_badge_css(badges)
    log(f"      バッジアニメ {len(badges)} 種（{', '.join('%s:%dx%d' % (k, v['w'], v['h']) for k, v in sorted(badges.items(), key=lambda kv: int(kv[0])))}）")

    log("[5/6] アイコン準備")
    icon_map, icon_base64, missing = build_icons(items, smi)
    log(f"      使用アイコン {len(icon_base64)} 種（不足 {missing} 件）")

    log("[6/6] HTML 出力")
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    meta = {
        "itemCount": len(site_items),
        "excludedCount": excluded_count,
        "opCount": len(ops),
        "generatedAt": now,
        "itemDatRevision": ITEM_DAT_REVISION,
        "textdataRevision": TEXTDATA_REVISION,
        "iconitemRevision": ICONITEM_REVISION,
        "itemtypeRevision": ITEMTYPE_REVISION,
        "itemDatSha256": item_sha,
        "note": "データ: outlawstone.com /data/scenario/red stone/item.dat + textdata.dat + iconitem.smi + itemtype.sad より生成",
        "footer": (
            f"item.dat rs-revision: {ITEM_DAT_REVISION}（/data/scenario/red%20stone/item.dat, sha256 {item_sha[:12]}…） / "
            f"textdata.dat: {TEXTDATA_REVISION} / iconitem.smi: {ICONITEM_REVISION} / itemtype.sad: {ITEMTYPE_REVISION}<br>"
            f"生成日時: {now} / アイテム {len(site_items)} 件 / オプション {len(ops)} 件"
        ),
    }
    html = template.read_text(encoding="utf-8")
    html = html.replace("/* BADGE_CSS_PLACEHOLDER */", badge_css)
    html = html.replace("/* RAW_DATA_PLACEHOLDER */", js_json(site_items))
    html = html.replace("/* DEV_DATA_PLACEHOLDER */", js_json(dev_items))
    html = html.replace("/* OPS_DATA_PLACEHOLDER */", js_json(ops))
    html = html.replace("/* ICON_MAP_PLACEHOLDER */", js_json(icon_map))
    html = html.replace("/* ICON_BASE64_PLACEHOLDER */", js_json(icon_base64))
    html = html.replace("/* META_PLACEHOLDER */", js_json(meta))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    log(f"      出力: {out} ({out.stat().st_size:,} bytes)")

    if debug_json:
        dbg = {"meta": meta, "items": site_items, "ops": ops, "job_map": {str(it["Index"]): it["usable_jobs"] for it in items}}
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        dbg_path = DEBUG_DIR / (out.stem + "_debug.json")
        dbg_path.write_text(json.dumps(dbg, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"      デバッグJSON: {dbg_path} ({dbg_path.stat().st_size:,} bytes)")

    log(f"完了: {time.time() - t0:.1f}秒")


def main(argv=None):
    ap = argparse.ArgumentParser(description="outlawstone アイテムDB 一括生成")
    ap.add_argument("--item-dat", type=Path, default=DEFAULT_ITEM_DAT)
    ap.add_argument("--textdata", type=Path, default=DEFAULT_TEXTDATA)
    ap.add_argument("--smi", type=Path, default=DEFAULT_SMI)
    ap.add_argument("--itemtype", type=Path, default=DEFAULT_ITEMTYPE)
    ap.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--debug-json", action="store_true", help="解析結果のデバッグJSONも出力する")
    args = ap.parse_args(argv)
    try:
        generate(args.item_dat, args.textdata, args.smi, args.itemtype, args.template, args.out, args.debug_json)
    except Exception as e:
        import traceback
        log(f"エラー: {e}")
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
