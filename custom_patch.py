#!/usr/bin/env python3
"""Aplica a customizacao do cliente RustDesk (perfil incoming/outgoing)."""
import os, re, sys, shutil

profile = (sys.argv[1] if len(sys.argv) > 1 else "").strip()
server  = (sys.argv[2] if len(sys.argv) > 2 else "").strip()
pubkey  = (sys.argv[3] if len(sys.argv) > 3 else "").strip()
if profile not in ("client-incoming", "admin-outgoing"):
    sys.exit("perfil invalido: %r" % profile)

CFG = "libs/hbb_common/src/config.rs"
PWD = "libs/hbb_common/src/password_security.rs"

# --- permissoes forcadas (NUNCA block-input / privacy-mode) ---
PERMS = {
    "enable-keyboard": "Y",
    "enable-clipboard": "Y",
    "enable-file-transfer": "Y",
    "enable-file-copy-paste": "Y",
    "enable-audio": "Y",
    "enable-camera": "Y",
    "enable-remote-printer": "Y",
    "enable-tunnel": "Y",
    "enable-remote-restart": "Y",
    "enable-terminal": "Y",
    "enable-perm-change-in-accept-window": "N",
}

overwrite = {
    "custom-rendezvous-server": server,
    "key": pubkey,
    "allow-remote-config-modification": "N",
    "enable-check-update": "N",
}
overwrite.update(PERMS)
if profile == "client-incoming":
    overwrite["access-mode"] = "incoming"
    overwrite["approve-mode"] = "password"
else:
    overwrite["access-mode"] = "outgoing"

local = {"lang": "pt-br", "enable-check-update": "N"}

builtin = {"hide-server-settings": "Y"}

if profile == "client-incoming":
    hard = {
        "conn-type": "incoming",
        "disable-settings": "Y",
        "disable-ab": "Y",
        "disable-account": "Y",
        "disable-installation": "Y",
    }
else:
    hard = {"conn-type": "outgoing"}


NAMES = {
    "overwrite": "OVERWRITE_SETTINGS",
    "local":     "OVERWRITE_LOCAL_SETTINGS",
    "builtin":   "BUILTIN_SETTINGS",
    "hard":      "HARD_SETTINGS",
}

def rust_map(data):
    body = "".join(
        '    m.insert("%s".to_string(), "%s".to_string());\n' % (k, v)
        for k, v in (data or {}).items()
    )
    return ('pub static ref %s: RwLock<HashMap<String, String>> = RwLock::new({\n'
            '    let mut m = HashMap::new();\n'
            '    %s'
            '    m\n});') % (data["__name__"], body)


def patch_statics(path):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    for key in ("overwrite", "local", "builtin", "hard"):
        name = NAMES[key]
        data = dict(globals().get(key) or {})
        data["__name__"] = name
        pat = re.compile(
            r"pub static ref %s: RwLock<HashMap<String, String>> = Default::default\(\);"
            % re.escape(name))
        if not pat.search(src):
            ctx = "\n".join(l for l in src.splitlines() if name in l)[:1500]
            sys.exit("static %s nao encontrado.\nOcorrencias:\n%s" % (name, ctx))
        src = pat.sub(rust_map(data), src, count=1)
    with open(path, "w", encoding="utf-8") as f:
        f.write(src)
    print("statics patcheados em", path)



def patch_password(path):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    pat = re.compile(
        r"pub fn update_temporary_password\(\) \{[^}]*\}")
    if not pat.search(src):
        sys.exit("update_temporary_password nao encontrado")
    src = pat.sub(
        "pub fn update_temporary_password() {\n"
        "    // no-op: mantem a senha estavel durante o processo\n"
        "}", src, count=1)
    with open(path, "w", encoding="utf-8") as f:
        f.write(src)
    print("senha patcheadia (estavel por processo) em", path)


patch_statics(CFG)
patch_password(PWD)

patch_statics(CFG)
patch_password(PWD)


def patch_check_update(path):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    pat = re.compile(r"void checkUpdate\(\) \{.*?\n\}", re.S)
    if not pat.search(src):
        print("AVISO: checkUpdate nao encontrado em", path)
        return
    src = pat.sub(
        "void checkUpdate() {\n  // no-op: atualizacao desativada\n}", src, count=1)
    with open(path, "w", encoding="utf-8") as f:
        f.write(src)
    print("checkUpdate desativado em", path)


patch_check_update("flutter/lib/common.dart")


# --- identidade visual (somente incoming) ---
if profile == "client-incoming":
    for d in ("res", "flutter/assets"):
        for n in ("icon.png", "tray-icon.png", "logo.png"):
            p = os.path.join(d, n)
            if os.path.isfile(p):
                shutil.copyfile("custom/icone.png", p)
                print("png ->", p)
    from PIL import Image
    for p in ("res/icon.ico", "flutter/windows/runner/resources/app_icon.ico"):
        if os.path.isfile(p):
            Image.open("custom/icone.png").save(
                p, sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])
            print("ico ->", p)
    for p in ("flutter/windows/runner/Runner.rc", "res/deb/DEBIAN/control"):
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                t = f.read()
            t = t.replace('"RustDesk"', '"Suporte MControl"').replace(">RustDesk<", ">Suporte MControl<")
            with open(p, "w", encoding="utf-8") as f:
                f.write(t)
            print("nome ->", p)
