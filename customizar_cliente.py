#!/usr/bin/env python3
"""Customizacao do cliente RustDesk para builds de suporte tecnico.

Uso:
    python3 custom_patch.py <perfil> <nome> <servidor> <chave_publica>

perfis:
    client-incoming   maquina que RECEBE acesso (so entrada)
    admin-outgoing    maquina que DA acesso (so saida)

Compativel com os builds Flutter (Windows/Linux) e Sciter (Windows 32 bits).
"""

import os
import re
import sys
import glob
import shutil

# ---------------------------------------------------------------- argumentos

profile = (sys.argv[1] if len(sys.argv) > 1 else "").strip()
company = (sys.argv[2] if len(sys.argv) > 2 else "").strip()
server = (sys.argv[3] if len(sys.argv) > 3 else "").strip()
pubkey = (sys.argv[4] if len(sys.argv) > 4 else "").strip()

if profile not in ("client-incoming", "admin-outgoing"):
    sys.exit("::error::perfil invalido: %r" % profile)
if not company:
    sys.exit("::error::nome do programa vazio")
if '"' in company or "\\" in company:
    sys.exit("::error::nome do programa nao pode conter aspas ou barras invertidas")
if any(c in company for c in '"\\='):
    sys.exit("::error::nome do programa contem caractere invalido")

COMPANY = company

CFG = "libs/hbb_common/src/config.rs"
PWD = "libs/hbb_common/src/password_security.rs"
DART = "flutter/lib/common.dart"
MAIN = "flutter/lib/main.dart"
TAB_PAGE = "flutter/lib/desktop/pages/desktop_tab_page.dart"


def rstr(value):
    """Escapa um valor para literal de string Rust."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


# ------------------------------------------------------------------ conteudo

# Travadas sempre ligadas: o suporte precisa funcionar sem dependencia
# de acao do cliente. Risco considerado baixo.
LOCKED = {
    "enable-keyboard": "Y",
    "enable-audio": "Y",
    "enable-clipboard": "Y",
    "enable-remote-restart": "Y",
}

# Desligadas por padrao: o tecnico pede e o cliente habilita na
# janela de aceite quando a demanda exigir.
DEFAULT_OFF = {
    "enable-file-transfer": "N",
    "enable-file-copy-paste": "N",
    "enable-camera": "N",
    "enable-remote-printer": "N",
    "enable-tunnel": "N",
    "enable-terminal": "N",
}


# Chaves em OVERWRITE_SETTINGS ficam imunes a alteracao:
# is_option_can_save() retorna false e set_option() recusa gravar.
overwrite = {
    # ---- COMENTAR CASO QUEIRA QUE O SERVER SEJA O PUBLICO ----
    # "custom-rendezvous-server": server,
    # "key": pubkey,
    # ---------------------------------------------------------
    "allow-remote-config-modification": "N",
    "enable-check-update": "N",
}

local = {
    "lang": "pt-br",
    "enable-check-update": "N",
}

builtin = {
    "hide-server-settings": "Y",
    # ---- CASO QUEIRA TRAVAR AS OPÇÕES DE PERMISSÕES CLICADAS PELO CLIENTE DURANTE A CONEXÃO ----
    # "enable-perm-change-in-accept-window": "N",
    # --------------------------------------------------------------------------------------------
}

if profile == "client-incoming":
    overwrite.update(LOCKED) 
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
    "defaults":  "DEFAULT_SETTINGS", 
    "local": "OVERWRITE_LOCAL_SETTINGS",
    "builtin": "BUILTIN_SETTINGS",
    "hard": "HARD_SETTINGS",
}
 
DATA = {
    "overwrite": overwrite,
    "defaults":  DEFAULT_OFF,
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


def rewrite(path, patterns, required=False):
    """Aplica substituicoes regex em um arquivo. Retorna o numero de trocas."""
    if not os.path.isfile(path):
        print("AVISO: %s nao encontrado, pulando" % path)
        return 0
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    total = 0
    for pattern, replacement in patterns:
        src, count = re.subn(pattern, replacement, src)
        total += count
    if total == 0:
        if required:
            sys.exit("::error::nada substituido em %s" % path)
        print("AVISO: nada substituido em %s" % path)
        return 0
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)
    print("  %d substituicoes em %s" % (total, path))
    return total


# ------------------------------------------------------------------ patches

def patch_statics(path):
    """Preenche os maps de configuracao na declaracao dos statics."""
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


def patch_app_name(path=CFG):
    """Titulo da janela, tray e strings de interface."""
    rewrite(path, [
        (r'pub static ref APP_NAME: RwLock<String> = RwLock::new\("RustDesk"\.to_owned\(\)\);',
         'pub static ref APP_NAME: RwLock<String> = RwLock::new("%s".to_owned());' % COMPANY),
    ], required=True)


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
    rewrite(path, [
        (r"void checkUpdate\(\)\s*\{.*?\n\}",
         "void checkUpdate() {\n  // no-op: atualizacao desativada\n}"),
    ])


def patch_resizable():
    """Mantem a janela redimensionavel: sem isso a title bar quebra X e arrasto."""
    rewrite(MAIN, [
        (r"setResizable\(\s*!bind\.isIncomingOnly\(\)\s*\)", "setResizable(true)"),
    ])
    rewrite(TAB_PAGE, [
        (r"setResizable\(\s*false\s*\)", "setResizable(true)"),
    ])


def patch_icons():
    """Aplica o icone personalizado (ambos os perfis)."""
    src_icon = "custom/icone.png"
    if not os.path.isfile(src_icon):
        print("AVISO: %s nao encontrado, pulando icones" % src_icon)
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


def patch_display_name():
    """Nome de exibicao (somente client-incoming)."""
    if profile != "client-incoming":
        print("  nome de exibicao mantido (outgoing)")
        return
    for target in ("flutter/windows/runner/Runner.rc", "res/deb/DEBIAN/control"):
        if not os.path.isfile(target):
            continue
        with open(target, encoding="utf-8") as fh:
            text = fh.read()
        text = text.replace('"RustDesk"', '"%s"' % COMPANY)
        text = text.replace(">RustDesk<", ">%s<" % COMPANY)
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(text)
        print("  nome ->", target)


def patch_desktop_files():
    """Arquivos .desktop do Linux: apenas Nome/Comentario (somente incoming)."""
    if profile != "client-incoming":
        return
    files = [p for p in glob.glob("**/*.desktop", recursive=True)
             if not p.startswith("target/") and not p.startswith("./target/")]
    for target in files:
        with open(target, encoding="utf-8") as fh:
            lines = fh.read().splitlines(keepends=True)
        changed = False
        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith(("Name=", "GenericName=", "Comment=")):
                if "RustDesk" in line or "rustdesk" in line:
                    key = stripped.split("=", 1)[0]
                    lines[i] = "%s=%s\n" % (key, COMPANY)
                    changed = True
        if changed:
            with open(target, "w", encoding="utf-8") as fh:
                fh.write("".join(lines))
            print("  desktop ->", target)

def patch_android():
    """Nome do app e icone do launcher Android."""
    # --- nome (strings.xml) ---
    for path in glob.glob("flutter/android/app/src/main/res/values*/strings.xml"):
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        new = re.sub(r'(<string name="app_name">)[^<]*(</string>)',
                     r"\g<1>%s\g<2>" % COMPANY, text)
        if new != text:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(new)
            print("  android label ->", path)

    # --- icone ---
    src_icon = "custom/icone.png"
    if not os.path.isfile(src_icon):
        return
    try:
        from PIL import Image
        icon = Image.open(src_icon)
        sizes = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
        for folder, size in sizes.items():
            base = "flutter/android/app/src/main/res/mipmap-%s" % folder
            if not os.path.isdir(base):
                continue
            for name in ("ic_launcher.png", "ic_launcher_round.png", "ic_launcher_foreground.png"):
                target = os.path.join(base, name)
                if os.path.isfile(target):
                    icon.resize((size, size), Image.LANCZOS).save(target)
                    print("  android ico ->", target)
    except ImportError:
        print("AVISO: Pillow indisponivel, icone android nao gerado")


# -------------------------------------------------------------------- main

print("=== custom_patch: perfil %s ===" % profile)
patch_statics(CFG)
patch_app_name()
patch_password(PWD)
patch_check_update(DART)
patch_resizable()
patch_icons()
patch_display_name()
patch_desktop_files()
patch_android()
print("=== concluido ===")


