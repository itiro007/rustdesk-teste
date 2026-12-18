#!/usr/bin/env python3
"""Customizacao do cliente RustDesk para builds de suporte tecnico.

Uso:
    python3 custom_patch.py <perfil> <servidor> <chave_publica>

perfis:
    client-incoming   maquina que RECEBE acesso (so entrada)
    admin-outgoing    maquina que DA acesso (so saida)
"""

import os
import re
import sys
import shutil

# ---------------------------------------------------------------- argumentos

profile = (sys.argv[1] if len(sys.argv) > 1 else "").strip()
server = (sys.argv[2] if len(sys.argv) > 2 else "").strip()
pubkey = (sys.argv[3] if len(sys.argv) > 3 else "").strip()

if profile not in ("client-incoming", "admin-outgoing"):
    sys.exit("::error::perfil invalido: %r" % profile)

CFG = "libs/hbb_common/src/config.rs"
PWD = "libs/hbb_common/src/password_security.rs"
DART = "flutter/lib/common.dart"
MAIN = "flutter/lib/main.dart"


def rstr(value):
    """Escapa um valor para literal de string Rust."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


# ------------------------------------------------------------------ conteudo

# Permissoes forcadas durante a sessao (somente client-incoming).
# NUNCA incluir enable-block-input (trava o teclado do cliente)
# nem enable-privacy-mode (esconde a tela do cliente).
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
}

# Chaves em OVERWRITE_SETTINGS ficam imunes a alteracao:
# is_option_can_save() retorna false e set_option() recusa gravar.
overwrite = {
    # ---- TESTE: descomente no build final ----
    # "custom-rendezvous-server": server,
    # "key": pubkey,
    # ------------------------------------------
    "allow-remote-config-modification": "N",
    "enable-check-update": "N",
}

local = {
    "lang": "pt-br",
    "enable-check-update": "N",
}

builtin = {
    # ---- TESTE: descomente no build final ----
    # "hide-server-settings": "Y",
    # ------------------------------------------
    "enable-perm-change-in-accept-window": "N",  
}

if profile == "client-incoming":
    overwrite.update(PERMS)
    overwrite["access-mode"] = "incoming"
    overwrite["approve-mode"] = "password"
    hard = {
        "conn-type": "incoming",
        "disable-settings": "Y",
        "disable-ab": "Y",
        "disable-account": "Y",
        "disable-installation": "Y",
    }
else:
    overwrite["access-mode"] = "outgoing"
    hard = {
        "conn-type": "outgoing",
    }

# --------------------------------------------------------------- helpers

NAMES = {
    "overwrite": "OVERWRITE_SETTINGS",
    "local": "OVERWRITE_LOCAL_SETTINGS",
    "builtin": "BUILTIN_SETTINGS",
    "hard": "HARD_SETTINGS",
}

DATA = {
    "overwrite": overwrite,
    "local": local,
    "builtin": builtin,
    "hard": hard,
}


def rust_initializer(name, data):
    body = "".join(
        '        m.insert("%s".to_string(), "%s".to_string());\n' % (rstr(k), rstr(v))
        for k, v in sorted(data.items())
    )
    return ("pub static ref %s: RwLock<HashMap<String, String>> = RwLock::new({\n"
            "        let mut m = HashMap::new();\n"
            "%s"
            "        m\n"
            "    });") % (name, body)


def patch_statics(path):
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    for key, name in NAMES.items():
        pattern = re.compile(
            r"pub static ref %s: RwLock<HashMap<String, String>> = Default::default\(\);"
            % re.escape(name))
        if not pattern.search(src):
            ctx = [ln for ln in src.splitlines() if name in ln][:6]
            sys.exit("::error::static %s nao encontrado em %s\nOcorrencias:\n%s"
                     % (name, path, "\n".join(ctx)))
        src = pattern.sub(rust_initializer(name, DATA[key]), src, count=1)
        print("  static %-26s -> %d chaves" % (name, len(DATA[key])))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)
    print("statics aplicados em", path)


def patch_password(path):
    """Mantem a senha one-time estavel durante todo o processo."""
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    pattern = re.compile(r"pub fn update_temporary_password\(\)\s*\{[^}]*\}")
    if not pattern.search(src):
        sys.exit("::error::update_temporary_password nao encontrado em %s" % path)
    src = pattern.sub(
        "pub fn update_temporary_password() {\n"
        "    // no-op: a senha permanece a mesma enquanto o app esta aberto\n"
        "}", src, count=1)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)
    print("senha estabilizada em", path)


def patch_check_update(path):
    """Desativa a busca e o banner de nova versao."""
    if not os.path.isfile(path):
        print("AVISO: %s nao encontrado, pulando" % path)
        return
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    pattern = re.compile(r"void checkUpdate\(\)\s*\{.*?\n\}", re.S)
    if not pattern.search(src):
        print("AVISO: checkUpdate nao encontrado em %s, pulando" % path)
        return
    src = pattern.sub(
        "void checkUpdate() {\n  // no-op: atualizacao desativada\n}", src, count=1)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)
    print("checkUpdate desativado em", path)


def rewrite(path, patterns):
    if not os.path.isfile(path):
        print("AVISO: %s nao encontrado, pulando" % path)
        return
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    total = 0
    for pattern, replacement in patterns:
        src, n = re.subn(pattern, replacement, src)
        total += n
    if not total:
        print("AVISO: nada substituido em %s" % path)
        return
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)
    print("  %d substituicoes em %s" % (total, path))


def patch_resizable():
    """Mantem a janela redimensionavel: sem isso a title bar quebra X e arrasto."""
    rewrite(MAIN, [
        (r"setResizable\(\s*!bind\.isIncomingOnly\(\)\s*\)", "setResizable(true)"),
    ])
    rewrite("flutter/lib/desktop/pages/desktop_tab_page.dart", [
        (r"setResizable\(\s*false\s*\)", "setResizable(true)"),
    ])


def patch_identity():
    """Icone e nome de exibicao (somente client-incoming)."""
    if profile != "client-incoming":
        return
    src_icon = "custom/icone.png"
    if not os.path.isfile(src_icon):
        print("AVISO: %s nao encontrado, pulando identidade visual" % src_icon)
        return

    for folder in ("res", "flutter/assets"):
        for name in ("icon.png", "tray-icon.png", "logo.png"):
            target = os.path.join(folder, name)
            if os.path.isfile(target):
                shutil.copyfile(src_icon, target)
                print("  png ->", target)

    try:
        from PIL import Image
        icon = Image.open(src_icon)
        for target in ("res/icon.ico",
                       "flutter/windows/runner/resources/app_icon.ico"):
            if os.path.isfile(target):
                icon.save(target, sizes=[(16, 16), (32, 32), (48, 48),
                                         (64, 64), (128, 128), (256, 256)])
                print("  ico ->", target)
    except ImportError:
        print("AVISO: Pillow indisponivel, .ico nao gerado")

    for target in ("flutter/windows/runner/Runner.rc", "res/deb/DEBIAN/control"):
        if not os.path.isfile(target):
            continue
        with open(target, encoding="utf-8") as fh:
            text = fh.read()
        text = text.replace('"RustDesk"', '"Suporte MControl"')
        text = text.replace(">RustDesk<", ">Suporte MControl<")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(text)
        print("  nome ->", target)


# -------------------------------------------------------------------- main

print("=== custom_patch: perfil %s ===" % profile)
patch_statics(CFG)
patch_password(PWD)
patch_check_update(DART)
patch_resizable() 
patch_identity()
print("=== concluido ===")

