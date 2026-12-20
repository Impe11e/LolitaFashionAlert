#!/usr/bin/env bash
# Install / update the bot on the server. Run from the repo folder: bash deploy/install.sh
set -e
cd "$(dirname "$0")/.."
sudo apt-get update -y
sudo apt-get install -y python3-venv
[ -d venv ] || python3 -m venv venv
venv/bin/pip install -q --upgrade pip
venv/bin/pip install -q -r requirements.txt
if [ ! -f .env ]; then
  cp .env.example .env
  echo ">>> Created .env — fill in your token and settings: nano .env"
  echo ">>> Then run again: bash deploy/install.sh"
  exit 0
fi
chmod 600 .env
sed "s#__DIR__#$(pwd)#g; s#__USER__#$(whoami)#g" deploy/mercari-bot.service | sudo tee /etc/systemd/system/mercari-bot.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable mercari-bot
sudo systemctl restart mercari-bot
sleep 3
sudo systemctl --no-pager status mercari-bot | head -n 5
echo ">>> Done. Logs: journalctl -u mercari-bot -f"
