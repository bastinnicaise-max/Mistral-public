#!/usr/bin/python3
"""NAS antiX : annonce a l'ESP32 que le PC s'eteint VOLONTAIREMENT.

Appele par /etc/init.d/nas-manual-off (lie dans rc0.d et rc6.d, AVANT
sendsigs et la coupure du reseau) lors d'une extinction ou d'un reboot
MANUEL : bouton physique, menu de l'interface graphique, sudo poweroff,
sudo reboot... Sans cette annonce, la veille anti-crash de l'ESP32
considere la chute comme un crash et rallume le PC 90 s plus tard.

Echec silencieux : on ne doit JAMAIS bloquer une extinction.
"""
import json
import os
import sqlite3
import urllib.request

CONFIG = "/etc/nas-server/config.json"


def candidates():
    urls = []
    token = ""
    db_path = ""
    try:
        cfg = json.load(open(CONFIG))
        token = cfg.get("esp32_token") or ""
        url = (cfg.get("esp32_url") or "").rstrip("/")
        # une URL mDNS (.local) peut ne plus se resoudre pendant l'arret :
        # on la garde en dernier recours seulement
        if url and ".local" not in url:
            urls.append(url)
        db_path = os.path.join(cfg.get("data_root") or "", "nas.db")
    except Exception:
        pass
    try:
        c = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True, timeout=2)
        for key in ("esp_ip_resolved",):
            row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            if row and row[0]:
                urls.append(str(row[0]).rstrip("/"))
        c.close()
    except Exception:
        pass
    urls.append("http://nas-power.local")
    return token, urls


def main():
    token, urls = candidates()
    body = json.dumps({}).encode()
    for u in urls:
        try:
            req = urllib.request.Request(
                u + "/api/manual_off", data=body,
                headers={"X-ESP-Token": token, "Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=2).read()
            break   # un seul succes suffit
        except Exception:
            continue


main()
