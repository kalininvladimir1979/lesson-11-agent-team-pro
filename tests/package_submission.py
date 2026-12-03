"""Build the submission ZIP from explicitly included sources and evidence."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
FILES = (".env.example", ".gitignore", "requirements.txt", "README.md", "СХЕМА.md", "ОТЧЁТ.md", "ЧТО_СДАВАТЬ.md", "СЦЕНАРИЙ_ВИДЕО.md")
EXTENSIONS = {
    "app": {".py", ".js", ".css", ".html", ".webp"},
    "tests": {".py", ".mjs"},
    "migrations": {".sql"},
    "evidence": {".md", ".json", ".png", ".txt"},
}


def main():
    target = ROOT / "Урок 11 — Команда агентов Pro.zip"
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
        for filename in FILES:
            archive.write(ROOT / filename, f"{ROOT.name}/{filename}")
        for directory, extensions in EXTENSIONS.items():
            for file in sorted((ROOT / directory).rglob("*")):
                relative = file.relative_to(ROOT)
                if file.is_file() and not file.is_symlink() and file.suffix in extensions and not any(p.startswith(".") for p in relative.parts):
                    archive.write(file, f"{ROOT.name}/{relative.as_posix()}")
    with ZipFile(target) as archive:
        if archive.testzip() is not None:
            raise RuntimeError("Обнаружена ошибка архива.")
        print(f"{target}: {len(archive.namelist())} файлов")


if __name__ == "__main__":
    main()
