---
name: rafiq
description: Installs, starts, fixes and removes Rafiq (رفيق), an Arabic-first voice assistant for Windows that waits for its name, sees the screen, opens apps and sites, clicks, types and draws in Paint by voice, using the person's own Gemini key. Use when someone wants a Jarvis or Skydive-like assistant, wants to control their PC by voice, or says ثبّت رفيق, شغّل المساعد, مساعد صوتي, تحكم بالجهاز بصوتي, or reports that Rafiq does not hear, answer or act.
---

# Rafiq (رفيق)

A Windows program that runs by itself in the background. This skill installs and looks after it; once started it does not need Claude. Answer the person in their own language and dialect.

## What it does

- Waits for «يا رفيق» or «جارفيس», recognised on the computer, or for the shortcut Ctrl+Alt+R, which starts and ends listening. Ctrl+Alt+D shuts the microphone for Rafiq only (other programs, such as Discord, still hear the person) and opens it again; a game or task that runs goes on.
- Works silently: it does the task and does not talk. What it heard, an answer to a question or a failure appears as short text at the top of the screen.
- Puts what was asked for in front of the person: it starts an app, a Steam or Epic game or a site, or switches to it when it already runs.
- Starts the first step while the person is still talking: «افتح كلود واكتب لكلود مرحبا…» opens the app, then types each word as it is said and corrects it in place. The command itself is never written. Writing goes on through pauses until «وقف», «خلص», «ابعث» (asks first), «يا رفيق», or 6 quiet seconds. «احذف آخر كلمة», «احذف آخر جملة» and «امسح كل شي» take back what it just wrote.
- «افتح ديسكورد وابعث لصديقي سمير …» opens that person's chat first and writes only the message; when the chat is not found, nothing is written.
- A lone «وقف» is recognised on the computer too, because the online service often returns nothing for one short word.
- A text to be composed («اكتب رسالة لمديري عن…») is written by the model once the request is complete.
- Searches in the YouTube tab that is already open, and opens a new tab only when asked or when a web search would replace another page.
- Changes YouTube's own volume while a video is in front («علي الصوت», «خلي الصوت 40»), and Windows' volume otherwise or for «صوت الجهاز». Also pause, full screen and next.
- Runs single simple commands (open, switch to, get out of, close, volume, YouTube, scroll) without a key.
- For everything else a Gemini Live session sees the screen as long as Rafiq listens, one picture a second (Google's limit) whenever something changed, like a slow video. It gets each finished request as text and answers with an action in about half a second to a second. It cannot repeat a step that worked, change the sound, close windows or open tabs unless the person's own words ask for it, and it ignores talk that is not meant for it. When the live session fails, single pictures to a normal Gemini model take over.
- Draws real pictures in Paint («ارسم لي يد تحكم ريزر»): it looks for a reference on Bing Images in the browser, copies it from the screen, closes that tab, and redraws it in Paint with closed outlines, up to about 25 colours mixed exactly, fills, and a last round with the pencil for thin lines and wrong spots. It takes about a minute and a half with the search. «ارسم هاي الصورة» uses a picture that is on the screen. An existing drawing is left alone.
- Shows where something is with a circle on the screen («وين أكبس؟»).
- Learns from its own requests. After a failure, a detour or a correction («لا، مش هيك»), it asks the model for one short lesson and keeps it in `~/.rafiq/lessons.json`; a misheard app name that turned out right is remembered too. The few lessons that fit go to Gemini with the next request, and one that misleads twice is dropped. «تذكر إنه …» teaches a fact, «شو تعلمت» shows it, «انسى كل اللي تعلمته» clears it. Secrets, long numbers, addresses and anything about permissions are not kept. This is a notebook, not training of the model. `learn: false` turns it off.
- Does long tasks of up to 45 steps or 6 minutes, drags with the mouse, and tries another way when one fails. It is told in words what each click brought up and whether the screen changed; steps that change nothing are never learned from, and after five in a row it stops and says so. Before an answer that can be given only once (a guess, a quiz) a thinking model examines the last pictures, which are sent to Gemini like the others. On a web map it works out the exact spot itself from the coastlines (`maps.py`; land data from Natural Earth, public domain). It does not play online games against other people for the user.
- Plays guess-the-place games alone («العب», «كمّل», «العب جولتين»; best on [OpenGuessr](https://openguessr.com), free, endless and without an account): it turns all the way round, walks on, zooms in on signs, thinks with a written guide to the countries of the world (`world.md`) and what it learned, never walks more than twice without a closer look, aims for less than 50 km and keeps looking until that is likely, zooms the map in on the place before it puts the pin, hands in, keeps a lesson from every round that was more than 150 km off, and goes on with the next round until the game is over, 20 rounds are played or the person says «وقف». A round takes up to 8 pictures-and-questions to Gemini. With friends it plays in a private OpenGuessr room («العب مع صاحبي» opens one and reads out its code; «العب» on the page of a room works too), always as a guest called «Rafiq AI» so that everyone there knows. It never plays matched opponents, duels or public rooms, and leaves the last round of a GeoGuessr challenge, which has a ranking, to the person. GeoGuessr's rules forbid automated play, also alone.
- Asks, in one small line at the top of the screen, only before it sends something to people, pays, deletes for good or types in a terminal; "ابعث" or "لا" can be said. Closing, writing and deleting text never ask. "وقف" or Esc twice stops it.

## Install

1. Windows 10 (2004) or 11, 64-bit, with a microphone and internet. macOS and Linux are not supported.
2. Tell the person what will be installed: Python packages in `~/.rafiq` (about 520 MB) and a speech model (about 145 MB). If Python 3.11 or newer is missing, ask before adding `-InstallPython`, which installs it with winget.
3. Run, from this skill's folder:
   ```
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/install.ps1
   ```
   It ends with a self-check. Fix any `FAIL` line before going on.
   Someone without Claude Code can unzip the folder and double-click `Install.cmd`; it also installs Python if it is missing.
4. Have the person open **Rafiq** from the Start menu. A settings window opens. **They** read what leaves the computer, paste their own Gemini key from https://aistudio.google.com/api-keys, tick the agreement and save.

Never ask for the key in chat, never type it, and never tick the agreement for them. Never put a key in a file.

Tell them once: on Gemini's free tier Google may use the content to improve its products, and there are daily limits. The paid tier removes the first and raises the second.

## Commands

`$py = "$HOME\.rafiq\venv\Scripts\python.exe"`

| Need | Command |
|---|---|
| Self-check | `& $py -m rafiq doctor` |
| Try one typed request | `& $py -m rafiq do "افتح الرسام"` |
| Stop the running program | `& $py -m rafiq stop` |
| Open settings | tray icon, or `& $py -m rafiq setup` when it is not running |
| Start with Windows | tray menu «شغّله مع ويندوز» |
| Forget the key | `& $py -m rafiq forget-key` |
| Remove everything | `scripts/uninstall.ps1` |

Settings are in `~/.rafiq/config.json`; stop the program before editing. Useful ones: `dialect` (of its short answers, for example "المصرية"), `wake_words`, `hotkey`, `mute_hotkey`, `follow_up_seconds` (how long it listens after a request, 10), `write_pause_seconds` (6), `speech_model`, `speech_languages`, `live_models` (the continuous view; empty turns it off), `agent_models` (single pictures, tried in order), `agent_thinking` (`minimal`; `low` is more careful and slower), `whisper_model` (`small` hears the name better and is slower), `input_device`.

## Problems

Read `~/.rafiq/rafiq.log` (no recordings and no key, but it can name apps and buttons; look before sharing it), then:

- **Does not wake:** run `doctor`. Check Windows Settings > Privacy > Microphone > desktop apps, and the default microphone. Try `whisper_model: "small"`. Names of two or more syllables work best.
- **Wakes but says it needs a key:** the key is missing. Open settings.
- **"Gemini رفض المفتاح" or a limit message:** the key or its quota. The person checks it in Google AI Studio.
- **«ما لقيت مكان أكتب فيه»:** no text field was found in the window in front. The person clicks the field, then asks again. Password fields and terminals are always refused.
- **A name is misheard:** the recognised text is shown at the top while the person talks. Names of apps can be added to `_ALIAS` in `apps.py`.
- **Costs:** listening is about $0.0064 a minute on the paid tier, only from the name until about 10 quiet seconds. The live session is billed for what it has seen at every request, up to about 12,000 tokens. Check https://ai.google.dev/gemini-api/docs/pricing for current prices. `live_models: []` turns the live session off: slower and cheaper.
- **Says a program is still opening:** its window did not come to the front in 20 seconds (40 for a game). Slow starts and games launched through another launcher do this; ask again once it is up.
- **The shortcut does nothing:** another program uses it; the log says so. Set another `hotkey`, for example "ctrl+shift+space".
- **Cannot click in one program:** a program running as administrator does not accept input from a normal one. This is Windows' protection; do not run Rafiq as administrator to get around it.
- **Drawing is refused:** Paint's window must be wide enough to show the tools and all colours. "No good reference" means the search showed nothing fitting: ask with a more exact name, or open a picture and say «ارسم هاي الصورة». Do not touch the mouse during that minute: that stops it.

## Changing it

The code is in `app/rafiq`: `intents.py` (instant Arabic commands), `apps.py` (Arabic names of apps and sites), `games.py` (Steam and Epic), `brain.py` (splits speech into steps), `talk.py` (live hearing, when to act, live writing), `front.py` (raising windows), `agent.py` (instructions, tools and limits of the model), `eyes.py` (the live session), `trace.py` (picture to pencil strokes), `control.py` (actions), `rules.py` (what asks first), `lessons.py` (what it learned), `ui.py`. Run `python -m pytest app/tests` after a change, then the installer again. Keep every action behind `Controller._do` or `_ask`: they hold the confirmations and the stop.

Built on Freefall (MIT). Keep `LICENSE` and `LICENSE-freefall` with every copy.
