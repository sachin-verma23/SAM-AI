# FIX_REPORT — poore project ka scan aur fixes (2026-12-26)

SAM ke poore code aur docs ko scan kiya, toote links aur problems dhoondhi, unhe theek kiya aur har fix ko test kiya. Neeche har problem ke liye likha hai ki pehle kya dikkat thi aur ab kya badla.

**Natija:** 10 problems theek huin. Tests pehle 126 the, ab **139/139 pass** hain (13 naye checks inhi fixes ke liye jode). Provider tests bhi **105/105 pass** hain. App asli mein chala kar dekha: 26 actions aur 3 plugins load hue, Gemini connect hua, aur startup par naya briefing chala.

---

## 1. Scan kaise kiya

| Check | Kya dekha | Natija |
|---|---|---|
| Compile | Har `.py` file | Sab compile hoti hain |
| pyflakes | Undefined names, galat imports | 1 asli bug (`dashboard/server.py`, `port`) |
| Docs ke links | Har `.md` ka har relative link aur `#anchor` | Sab links sahi |
| Docs mein file names | `` `file.py` `` jaisi har line | Sab ya to maujood hain, ya runtime/setup par banti hain, ya jaan-boojhkar "missing" likhi hain (upstream ke 22 plugins) |
| Tools | `actions/` + `plugins/` registry, offline tool list, `_ONLINE_ONLY_TOOLS`, prompts mein tool names | Koi toota naam nahi |
| `player.*` / `self.ui.*` | Har call ka method SamUI par hai ya nahi | Sab theek (kuch main.py chalte waqt jodta hai, sab `hasattr`/`getattr` se guarded) |
| Policy keys, config getters | Har use ki gayi key/function maujood hai | Sab theek |
| Project imports | `from core.x import y`, har `y` maujood hai | Sab theek (`plugins._whatsapp_core` guarded hai) |
| Dashboard | HTML ke links aur API routes | Sab routes maujood |
| Plugins ko asli input dekar chalaya | Float/string numbers, `None` | 1 bug (randomizer) |
| SAM ke apne naye commits | `2966f98`, `96f0f8d`, `4ce971f`, `643fa03` | 2 problems (gesture race, startup skill) |
| AUDIT_REPORT ke open items | M3, M5, M6, M9, L4, L6, L7 | 5 theek kiye, 2 jaan-boojhkar chhode (wajah neeche) |

---

## 2. Problems aur fixes

| # | Kahan | Pehle kya problem thi | Ab kya fix kiya | Kaise test kiya |
|---|---|---|---|---|
| 1 | `core/gestures.py` | Gestures jaldi off/on karne par purana aur naya run ek hi stop signal share karte the. `start()` us signal ko clear kar deta tha, to jo purana run abhi band ho raha tha wo **dobara zinda** ho jaata. Natija: do loop, camera do baar khulta, har gesture do baar chalta. SAM ke apne fix (`2966f98`) mein bhi purana run naye run ka status "off" kar sakta tha. | Har run ko **apna alag stop signal**. `start()` purane run ke rukne ka 3 s tak intezaar karta hai. Status sirf current run badal sakta hai (`_set_status`, `_current`). Bekaar `status` property hata di. | Unit test (2 checks). Asli camera par 3 baar turant off/on: **sirf 1 thread**; band karne par 0. |
| 2 | `dashboard/server.py` | Linux par firewall kholte waqt code undefined `port` padhta tha, isliye crash (`NameError`) ho jaata. | Har port (HTTP aur HTTPS) ke liye loop. Kaam ab `_open_linux_port(port)` mein hai. | Test mein Linux firewall fake kiya: dono port khule, crash nahi. |
| 3 | `sam_skills/randomizer.py` | Gemini number `20.0` ya `"12"` bhejta hai, plugin sirf `int` maanta tha. "20 sided dice" bolne par bhi **6 wala** dice ghoomta tha. `type` khaali ya `None` hone par crash hota tha. "die" samajh nahi aata tha. | `20`, `20.0`, `"20"` sab chalte hain. Kabhi crash nahi karta. "die", "roll", "toss", "sikka" bhi samajhta hai. | 2 checks, saare inputs par chalaya. |
| 4 | `sam_skills/startup_sachin_tasks.py` + Opening briefing | SAM ne ye skill "startup par greet karo, pending tasks dikhao, news mat dikhao" ke liye banayi thi. Teen dikkatein thin: (a) usme **3 nakli tasks** hardcoded the ("Review project proposal"…), (b) startup par use koi chalata hi nahi tha, (c) briefing mein news ab bhi on thi. | Skill ab **asli** pending kaam padhti hai: aane wale reminders aur adhoore background tasks. Kuch na ho to "Nothing pending" bolti hai. Opening briefing routine mein `news: false` kiya, aur `extra` = "call startup_sachin_tasks". | 2 checks fake data par. Asli launch par startup mein skill chali, news nahi aayi. |
| 5 | `actions/computer_control.py` (audit M3) | `user_data` mein aapka naam ya email memory mein na ho to **random nakli naam/email** lauta deta tha, jaise wo aapka ho. SAM use asli form mein type kar sakta tha. | Ab `status=ask` lautata hai, yaani SAM aapse puchega. Nakli data sirf `random_data` se milega, jab aap khud maangein. | 1 check. |
| 6 | `actions/dev_agent.py` (audit M5) | `_open_vscode` hamesha "opened" bolta tha, chahe VS Code install ho ya na ho (`shell=True`, output DEVNULL mein). Ye AGENTS.md ka rule bhi todta tha. | Sirf wahi launcher chalata hai jo maujood ho, bina shell ke. Exit code aur output dekhkar faisla karta hai aur fail hone par wajah log karta hai. | 1 check (launcher na ho to `False`). |
| 7 | `gui/window.py` (audit M9) | Kuch bhi copy karte hi clipboard panel text screen par dikha deta tha, **password manager se copy kiye password bhi**. | Password manager jis text ko "private" mark karte hain, wo nahi dikhta. Password jaisa ek shabd (letters, number aur symbol mila hua) bhi nahi dikhta. Normal text aur links pehle jaise dikhte hain. | 1 check. |
| 8 | `actions/weather_report.py` (audit M6) | Weather tool sirf Google search khol deta tha aur "Showing the weather" bolta tha. SAM mausam **bata nahi sakta tha**. | Open-Meteo (free, bina API key, sirf shehar ka naam jaata hai): abhi ka temperature aur aaj, kal, parso ka forecast. Bolkar batata hai aur screen par bhi dikhata hai. Internet na ho to browser search kholta hai aur saaf bolta hai ki ye sirf search hai. | 3 checks bina network ke. Delhi aur Mumbai par asli API se chalaya. |
| 9 | `main.py` (audit L7) | Dashboard broadcast tasks ka reference nahi rakha jaata tha, isliye wo beech mein garbage-collect hokar adhoore reh sakte the. | `_keep_task(...)` mein lapeta. | Compile + app launch. |
| 10 | Docs | `brain.md` mein plugins ki list purani thi, SAM ke naye commits table mein nahi the, aur "only `_template.py` exists" galat tha. AUDIT_REPORT mein likha tha ki purana README `docs/` mein hai, jabki wo hata diya gaya tha. | Dono files sahi kar di. AUDIT_REPORT ke fix table mein M3, M5, M6, M9 aur L7 "Fixed" kiye, aur L4/L6 ke saath wajah likhi. | Link checker dobara chalaya. |

---

## 3. Jo jaan-boojhkar nahi badla

| Cheez | Wajah |
|---|---|
| L4 `SamUI("face.png")` | Argument bekaar hai par nuksaan nahi. Badalne ke liye window ka constructor chhoona padta. |
| L6 `Popen` patch `startupinfo` hata deta hai | Ye purane shared-STARTUPINFO bug ke khilaf jaan-boojhkar kiya gaya tha. Windows phir bhi `CREATE_NO_WINDOW` se chhupi rehti hain. |
| L8 copy kiye hue `_get_api_key()` helpers | Kaam karte hain. Sirf safai ka kaam hai, koi bug nahi. |
| M7 tool calls ek ke baad ek | Gemini Live loop ka design hai. |
| H1 upstream ke 22 plugins, H3 WhatsApp blind typing | Features hi maujood nahi hain. Inhe banana naya kaam hai, fix nahi. |
| `sam_skills/sleep_mode.py` `ctypes` use karta hai | Naya safety scan (`96f0f8d`) aisi nayi skill ko mana kar dega. Ye skill scan se pehle bani thi aur sirf screen lock karti hai, isliye rakhi. |
| "News watch" routine (har 2 ghante, 08–22) | Aapne sirf **startup** se news hatane ko kaha tha. Ise bhi band karna ho to bolein "news watch band karo". |
| `memory/routines.json` | Startup ka naya setting isi file mein hai, jo git mein nahi jaati (personal data). Doosre laptop par briefing default rahegi; wahan SAM ko ek baar bol dein. Purani file ka backup scratchpad mein liya tha. |

---

## 4. Badli hui files

`core/gestures.py`, `dashboard/server.py`, `sam_skills/randomizer.py`, `sam_skills/startup_sachin_tasks.py`, `actions/computer_control.py`, `actions/dev_agent.py`, `actions/weather_report.py`, `gui/window.py`, `main.py`, `tests/sam_tests.py` (naya `test_scan_fixes`, 13 checks), `brain.md`, `AUDIT_REPORT.md`, `FIX_REPORT.md` (ye file).

Git ke bahar: `memory/routines.json` (Opening briefing: news off, startup skill on).
