import re,json
from importlib.resources import files
english=False
ukrainian=False
uk_words=json.loads(files("panels").joinpath("uk.json").read_text(encoding="utf8"))
words=json.loads(files("panels").joinpath("en.json").read_text(encoding="utf8"))
def tr(text):
    if not (english or ukrainian) or not isinstance(text,str):return text
    if ukrainian and text in uk_words:return uk_words[text]
    for prefix,en,uk in (("Сохранение повтора — ","Save replay — ","Зберегти повтор — "),("Сохранено в ","Saved to ","Збережено в ")):
        if text.startswith(prefix):return (uk if ukrainian else en)+text[len(prefix):]
    if text in words:return words[text]
    if not re.search("[а-яА-Я]",text):return text
    if "\n" in text:return "\n".join(tr(s) for s in text.split("\n"))
    if text.endswith(" — готово"):return tr(text[:-9])+" — done"
    for ru,en in (("А","A"),("Б","B")):
        other="B" if en=="A" else "A"
        if text.startswith("ЦП сильнее у "+ru):return f"{en} leads on CPU, {other} on graphics"
        if text.startswith("Для высокого разрешения присмотритесь к "+ru):return f"Consider {en} for higher resolutions. Check CPU benchmarks for {other} in CPU-heavy games."
        if text.startswith("Сборка "+ru+" лидирует"):return f"Build {en} leads in both tests"
        if text.startswith("Вариант "+ru+" впереди на "):return f"Option {en} leads by "+text.split()[-1]
        if text.startswith("У "+ru+" выше балл"):return f"{en} has the higher "+("CPU" if "процессора" in text else "GPU")+" score"
    for a,b in [("Несохранённые данные могут быть потеряны.","Unsaved work may be lost."),("Не хватает ","Short by "),("После установки останется ","Free after installation: "),(" с учётом резерва 10 ГБ"," including the 10 GB reserve"),("резерв 10 ГБ сохранён","10 GB reserved"),("Выбранные (","Selected ("),("Выбрать все (","Select all ("),("Открыть ","Open "),("Запустите буфер и нажмите ","Start the buffer and press "),(" во время игры."," while playing."),("Папка переместится в ","The folder will move to "),("Приложения смогут открыть её по старому пути.","Apps can still use the original path."),("Файлов: ","Files: "),("Сохранено в ","Saved to "),("Вернуть на ","Restore to "),("Проверено файлов: ","Files checked: "),(" МБ"," MB"),(" ГБ"," GB"),(" КБ"," KB"),(" мс"," ms")]:
        text=text.replace(a,b)
    return text

HELP=[
[("Cleanup","Scan first, review the categories, then clean selected files. Locked files are skipped. Emptying the Recycle Bin is permanent."),("Storage","Close the game before moving files. Restore originals before updating. Keep at least 10 GB free on C:.")],
[("Original files","Select a clean game folder. NexaPC records hashes and sizes without copying the whole game."),("Loadouts","Add trusted folders or archives. Close the game before activating a loadout or restoring originals.")],
[("Boost","Add the game executable. Use Ctrl + Shift + B to switch modes. Only select background processes you can safely pause."),("Restore","Restore normal mode to resume apps and reset priorities. Clearing standby memory can slow down repeated loads.")],
[("Instant replay","Install FFmpeg, select a buffer length and start recording. Auto checks NVIDIA NVENC and AMD AMF. You can also choose an encoder manually."),("Clips","Press Alt + F10 or your chosen shortcut to save a replay. Trim the start and end in seconds and save a copy.")],
[("Counter-Strike 2","Choose the game folder. Close the game to move or restore individual maps. Restore files before updates."),("Performance","Run a 30-second test during gameplay. Use the same scene for comparisons. Kill highlights require GSI.")],
[("World of Tanks","Select the game folder, then choose maps or shared packs. Restore originals before installing updates."),("Battles","Use the monitor to review performance and battle loading times. The replays tab opens your saved battles.")],
[("Startup","Select the folder containing RustClient.exe. Enable launch timing before starting Rust."),("SSD and RAM","Record file reads for a loading stage. Close Rust before copying files. To preload data, wait for the read to finish before launch."),("Servers","Enter an IP address and game port. Use the query port to join via Steam or paste the copied command into the F1 console.")],
[("Bookmarks","Paste a GitHub URL or owner/repository. Pin projects locally. Removing a bookmark does not affect GitHub."),("Releases","Open the repository or its releases in your browser.")],
[("Links","Open installed launchers or visit Rockstar and the third-party Portwatch site."),("Space","Enter your estimated install size. This check reserves 10 GB on C: and does not move files.")],
[("Search","Choose a comparison mode and click a component to search. Press Enter for the first result or Esc to cancel."),("Scores","The percentage is relative to the lower score. Click a score to see Technical City. These December 2026 scores do not predict FPS. Missing scores are never estimated.")],
[("FPS estimates","Choose your components or detect them locally. These rough ranges use aggregate scores and estimated game profiles. They are not benchmarks. Maps, drivers and memory can change results.")]]

HELP.append([("PUBG","Choose the PUBG folder containing TslGame. Measure the same training route for 30 seconds with boost on and off. Compare 1% lows. INI backups are stored outside the game.")])

HELP.append([("Overlay","Press the shortcut in a game to show or hide metrics. Use borderless windowed mode.")])
