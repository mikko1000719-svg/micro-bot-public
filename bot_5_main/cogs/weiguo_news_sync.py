import os, re, json, sqlite3, datetime, urllib.request, base64
import discord
from discord.ext import commands

DB = "/opt/shield_api/shield_dynamic.db"
MEDIA_DIR = "/opt/bot/docs/media"
NEWS_HUB_ID = 1587752047652905035

def get_all_gemini_keys():
    keys = []
    for env_p in ("/opt/bot/.env", "/opt/customs/.env"):
        if os.path.exists(env_p):
            for l in open(env_p, encoding="utf-8"):
                if ("GEMINI" in l or "GOOGLE_API" in l) and "=" in l:
                    val = l.split("=", 1)[1].strip().strip('"').strip("'")
                    for k in val.split(","):
                        if k.strip() and k.strip() not in keys:
                            keys.append(k.strip())
    return keys

def ai_strict_classify_and_format(nation, raw_text):
    s = raw_text.strip() or "媒體公告"
    keys = get_all_gemini_keys()
    prompt = f"""你是「微國中央公報院・國文大師」。請通讀以下來自「{nation}」的投稿原文，依上下文主旨分類並做「微幅潤飾」：
---
{s[:1500]}
---
規則：
1. 絕不退稿、不過濾任何內容。
2. 【10 位國文絕師聯合審查團（文字＋公文圖片雙重核定）最高鐵則】：
1. 必須同時通讀「完整文字內文」與「所有附帶公文/圖片內容」的整體比重，不可僅看標題或局部詞彙誤判！
2. 凡是「新年快樂、元旦祝賀、節日賀詞」類貼文，無論發布者是誰，一律統一歸類為「娛樂與社群」（嚴禁放入國家政令）！
3. 凡是「政府公告、接管特區、行政命令、人事任命、國家年度回顧」（包含以公文圖片形式發布者），一律歸類為「國家政令」，絕不可誤判為娛樂！
4. 從以下六類嚴格擇一：國家政令、外交建交、軍事安全、選舉人事、運動、娛樂與社群。

