#!/bin/sh
# lamp-doctor.sh — diagnose "lamps unreachable" by testing the 3 causes IN ORDER
# (Benoit's triad, 2026-07-04):
#   1. Mac not on the stage Wi-Fi (YOUR-WIFI)   -> join it
#   2. Mango crashed / radio down                -> power-cycle the router
#   3. lamps powered off or radio-napping        -> deauth kick, else replug lamps
# NEVER trust the GL.iNet web panel: it renders from service-worker CACHE even
# with the router dead. Ground truth = air scan + SSH + TCP probes (this script).
# Same config file as the engine: $OPENLAMP_LAMPS_DIR, else next to this script.
CFG="${OPENLAMP_LAMPS_DIR:-$(cd "$(dirname "$0")" && pwd)}/tuya-lamps.json"
PY=/usr/bin/python3
router() { $PY -c "import json,os,sys;print(os.path.expanduser((json.load(open(sys.argv[1])).get('router') or {}).get(sys.argv[2]) or ''))" "$CFG" "$1"; }
SSID=$(router ssid)
HOST=$(router host)
KEY=$(router ssh_key)
if [ -z "$HOST" ] || [ -z "$KEY" ]; then
  echo "✖ [router].host et [router].ssh_key manquent dans $CFG"
  echo "  → les deviner reviendrait à sonder le réseau de quelqu'un d'autre : on s'arrête."
  exit 1
fi
# One line per lamp: name|mac as the router prints it|address|port (WLED: HTTP, Tuya: 6668)
lamps() {
  $PY - "$CFG" <<'EOF'
import json, sys
for l in json.load(open(sys.argv[1]))["lamps"]:
    mac = "".join(c for c in l.get("mac") or "" if c.isalnum()).upper()
    mac = ":".join(mac[i:i + 2] for i in range(0, len(mac), 2))
    if l.get("type") == "wled":
        host, _, port = (l.get("host") or "").partition(":")
        port = port or 80
    else:
        host, port = (l.get("ips") or {}).get(l.get("last") or "") or "", 6668
    if mac or port != 6668:
        print(l.get("name") or mac, mac, host, port, sep="|")
EOF
}

echo "— cause 2 d'abord (la plus structurante) : le Mango émet-il ?"
if ping -c 1 -t 2 "$HOST" >/dev/null 2>&1; then
  echo "  ✅ routeur joignable ($HOST)"
else
  # PIEGE macOS (appris 2026-07-04) : system_profiler CAVIARDE les noms de SSID
  # sans permission Localisation -> "absent du scan" ne prouve RIEN. On tente
  # directement la re-jointure (marche meme si le scan est aveugle ; l'erreur
  # -3900 est cosmetique, l'association suit souvent quand meme).
  networksetup -setairportnetwork en0 "$SSID" >/dev/null 2>&1
  sleep 8
  if ping -c 2 -t 3 "$HOST" >/dev/null 2>&1; then
    echo "  🟡 CAUSE 1 (resolue) : le Mac n'etait pas sur $SSID -> re-jointure OK."
  else
    echo "  🔴 CAUSE 2 probable : $HOST muet meme apres re-jointure."
    echo "     MAIS verifier d'abord depuis un AUTRE appareil (iPhone -> http://$HOST)."
    echo "     Si l'iPhone repond : probleme cote Mac (bail fantome, radio) -> couper/rallumer le Wi-Fi du Mac."
    echo "     Si l'iPhone ne repond pas non plus : debrancher/rebrancher le routeur (JAMAIS de reboot SSH)."
    exit 2
  fi
fi

echo "— cause 3 : les lampes"
FAIL=0
while IFS='|' read -r NAME MAC IP PORT; do
  [ -n "$NAME" ] || continue
  TCP=ko; [ -n "$IP" ] && $PY -c "
import socket,sys
s=socket.socket(); s.settimeout(2)
sys.exit(0 if s.connect_ex((sys.argv[1],int(sys.argv[2])))==0 else 1)" "$IP" "$PORT" 2>/dev/null && TCP=OK
  if [ "$TCP" = "OK" ]; then
    echo "  ✅ $NAME : répond ($IP, port $PORT)"
    continue
  fi
  FAIL=1
  if [ -z "$MAC" ]; then                    # WLED sans "mac" : le routeur ne peut pas nous aider
    echo "  🔴 $NAME : ne répond pas ($IP) -> vérifier l'alimentation, ou l'adresse dans la config."
    continue
  fi
  ASSOC=$(ssh -n -i "$KEY" -o BatchMode=yes -o ConnectTimeout=5 "root@$HOST" \
    "iwinfo ra0 assoclist 2>/dev/null" 2>/dev/null | grep -ic "$MAC")
  if [ "$ASSOC" -ge 1 ]; then
    echo "  🟡 $NAME ($MAC) : associée mais port $PORT fermé (sieste radio / créneau occupé)"
    echo "     -> déauth : ssh root@$HOST 'iwpriv ra0 set DisConnectSta=$MAC'"
  else
    echo "  🔴 CAUSE 3 : $NAME ($MAC) absente du Wi-Fi -> lampe éteinte ou en boot."
    echo "     -> vérifier l'alimentation / débrancher-rebrancher la lampe."
  fi
done <<EOF
$(lamps)
EOF
exit $FAIL
