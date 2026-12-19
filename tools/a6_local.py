"""Read the A6 sensors or operate only the lamp relay on the local network."""
import argparse
import asyncio
import getpass
import json

from core.a6 import A6Controller, ControllerError


async def run(board, action):
    if action in ("lamp_on", "lamp_off"):
        await board.command(action, actor_id="local-cli")
    elif action != "status":
        raise ValueError("Unsupported action")
    state = await board.status()
    print(json.dumps(state, ensure_ascii=False))
    if action != "status" and state["lamp"] != (action == "lamp_on"):
        raise SystemExit("Плата не подтвердила запрошенное состояние реле света.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ip", help="Private IPv4 address of the board")
    parser.add_argument("action", choices=("status", "lamp_on", "lamp_off"), default="status", nargs="?")
    args = parser.parse_args()
    password = getpass.getpass("Пароль HTTP API платы: ")
    board = A6Controller("http://" + args.ip, "garage", password)
    try:
        asyncio.run(run(board, args.action))
    except ControllerError as exc:
        raise SystemExit(exc.message) from None


if __name__ == "__main__":
    main()
