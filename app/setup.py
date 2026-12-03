import argparse
import getpass
import os
from pathlib import Path

from cryptography.fernet import Fernet

from .seed import ILYA, MARINA, seed
from .store import Store, password_hash

ACCOUNTS = (
    ("admin", "Администратор", "admin", 0),
    ("developer", "Разработчик", "dev", 0),
    ("marina", MARINA, "student", 1),
    ("ilya", ILYA, "student", 1),
)


def initialize(store, passwords):
    if len(set(passwords.values())) != len(ACCOUNTS):
        raise ValueError("Задайте разные пароли для всех ролей.")
    with store.db(write=True) as db:
        if db.execute("SELECT 1 FROM users").fetchone():
            raise ValueError("Локальные учётные записи уже настроены.")
        for login, name, role, training in ACCOUNTS:
            db.execute("INSERT INTO users(login,name,password,role,training) VALUES(?,?,?,?,?)",
                       (login, name, password_hash(passwords[login]), role, training))
        seed(db)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=".local/lesson.sqlite")
    parser.add_argument("--env", default=".local/runtime.env")
    args = parser.parse_args()
    store = Store(args.db)
    with store.db() as db:
        if db.execute("SELECT 1 FROM users").fetchone():
            parser.exit(1, "Локальные учётные записи уже настроены.\n")
    passwords = {}
    for login, *_ in ACCOUNTS:
        while True:
            value = getpass.getpass(f"Пароль для {login} (от 10 символов): ")
            if len(value) >= 10 and value not in passwords.values():
                passwords[login] = value
                break
            print("Введите уникальный пароль от 10 символов.")
    env = Path(args.env)
    env.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not env.exists():
        fd = os.open(env, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as handle:
            import shlex
            handle.write("LESSON_MASTER_KEY=" + Fernet.generate_key().decode()
                         + "\nLESSON_DB=" + shlex.quote(str(Path(args.db).resolve())) + "\n")
    initialize(store, passwords)
    print(f"Учётные записи созданы. Файл окружения: {env}")


if __name__ == "__main__":
    main()
