#!/usr/bin/env python3
"""Customizacao do cliente RustDesk 1.5.3 para builds de suporte tecnico.

Uso:
    python3 customizar_cliente.py <perfil> <nome> <servidor> <chave_publica>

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
if any(c in company for c in '"\\='):
    sys.exit("::error::nome do programa contem caractere invalido")

COMPANY = company

# Log extra no gate de file-transfer. Util para validar o patch em campo;
# trocar para False na release.
DEBUG_FILE_LOG = False

# -------------------------------------------------------------------- paths

CFG = "libs/hbb_common/src/config.rs"
PWD = "libs/hbb_common/src/password_security.rs"
COMMON = "src/common.rs"
CONN = "src/server/connection.rs"
DART = "flutter/lib/common.dart"
MAIN = "flutter/lib/main.dart"
TAB_PAGE = "flutter/lib/desktop/pages/desktop_tab_page.dart"
SERVER_PAGE = "flutter/lib/desktop/pages/server_page.dart"

# Marcadores de ancora. Permitem que o workflow verifique, por busca literal,
# que cada patch entrou.
PATCH_MARKER = "PATCH-CUSTOM:file-login"
PATCH_MARKER_LOCK = "PATCH-CUSTOM:locked-permission"

# ------------------------------------------------- politicas de permissao
#
# Só importa o que tem botao na janela de aceite (server_page.dart, GridView).
# Os 8 botoes: keyboard, clipboard, audio, file, restart, recording,
# block_input, privacy_mode.

# Nascem LIGADOS e o botao fica travado.
LOCKED = {
    "enable-keyboard": "Y",
    "enable-audio": "Y",
    "enable-clipboard": "Y",
    "enable-remote-restart": "Y",
}

# Os mesmos, em nome de UI (o que o Dart envia em cmSwitchPermission).
LOCKED_UI = ["keyboard", "clipboard", "audio", "restart"]

# Nascem DESLIGADOS e o botao fica livre.
DEFAULTS = {
    "enable-file-transfer": "N",
    "enable-record-session": "N",
    "enable-block-input": "N",
    "enable-privacy-mode": "N",
}

# ---- NAO controlam nenhum botao; ausentes, ficam LIGADOS (option2bool("")).
# ---- Descomente se quiser restringir camera / terminal / tunnel / impressora.
# EXTRA_DEFAULT_OFF = {
#     "enable-file-copy-paste": "N",
#     "enable-camera": "N",
#     "enable-remote-printer": "N",
#     "enable-tunnel": "N",
#     "enable-terminal": "N",
# }

# Injetado em src/common.rs.
HELPER_RUST = (
    '/// Nome usado na UI (cmSwitchPermission) -> chave de configuracao.\n'
    'pub fn runtime_permission_key(name: &str) -> Option<&\'static str> {\n'
    '    Some(match name {\n'
    '        "keyboard"     => "enable-keyboard",\n'
    '        "clipboard"    => "enable-clipboard",\n'
    '        "audio"        => "enable-audio",\n'
    '        "restart"      => "enable-remote-restart",\n'
    '        "file"         => "enable-file-transfer",\n'
    '        "recording"    => "enable-record-session",\n'
    '        "block_input"  => "enable-block-input",\n'
    '        "privacy_mode" => "enable-privacy-mode",\n'
    '        _ => return None,\n'
    '    })\n'
    '}\n'
    '\n'
    '/// true quando o perfil travou a permissao (chave em OVERWRITE_SETTINGS).\n'
    'pub fn is_locked_runtime_permission(name: &str) -> bool {\n'
    '    match runtime_permission_key(name) {\n'
    '        Some(k) => config::OVERWRITE_SETTINGS.read().unwrap().contains_key(k),\n'
    '        None => false,\n'
    '    }\n'
    '}\n'
    '\n'
    '/// Chaves de permissao decididas em runtime (janela de aceite).\n'
    '/// O handler SwitchPermission grava aqui. Serve para a decisao sobreviver\n'
    '/// as reconexoes da sessao: quando o controle cai e o peer reconecta, nasce\n'
    '/// um NOVO Connection com os campos de volta ao padrao, e o login de\n'
    '/// file-transfer era recusado. O mapa e descartado quando o app encerra.\n'
    'pub static RUNTIME_PERMISSIONS:\n'
    '    std::sync::RwLock<std::collections::HashMap<String, bool>> =\n'
    '    std::sync::RwLock::new(std::collections::HashMap::new());\n'
    '\n'
    '/// Grava a decisao de runtime. Chaves travadas pelo perfil sao ignoradas.\n'
    'pub fn set_runtime_permission(key: &str, enabled: bool) {\n'
    '    if config::OVERWRITE_SETTINGS.read().unwrap().contains_key(key) {\n'
    '        log::info!("locked permission ignored: {}", key);\n'
    '        return;\n'
    '    }\n'
    '    RUNTIME_PERMISSIONS\n'
    '        .write()\n'
    '        .unwrap()\n'
    '        .insert(key.to_string(), enabled);\n'
    '    log::info!("runtime permission {} = {}", key, enabled);\n'
    '}\n'
    '\n'
    'pub fn get_runtime_permission(key: &str) -> Option<bool> {\n'
    '    RUNTIME_PERMISSIONS.read().unwrap().get(key).copied()\n'
    '}\n'
    '\n'
)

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
    # ---- CASO QUEIRA TRAVAR AS OPCOES DE PERMISSOES CLICADAS PELO CLIENTE ----
    # "enable-perm-change-in-accept-window": "N",
    # ------------------------------------------------------------------------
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
    "defaults": "DEFAULT_SETTINGS",
    "local": "OVERWRITE_LOCAL_SETTINGS",
    "builtin": "BUILTIN_SETTINGS",
    "hard": "HARD_SETTINGS",
}

DATA = {
    "overwrite": overwrite,
    "defaults": DEFAULTS,
    "local": local,
    "builtin": builtin,
    "hard": hard,
}


def rstr(value):
    """Escapa um valor para literal de string Rust."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _write(path, src):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)


# ------------------------------------------------- checagem de balanceamento
#
# Ajudante DIAGNOSTICO, nunca um portao: contar chaves fora de um parser Rust
# real e unreliable (raw strings, macros, atributos). Ele so imprime avisos com
# numeros de linha para acelerar depuracao; o script NAO aborta por causa dele.
# Para validar sintaxe de verdade use `rustfmt --check` no workflow.

def _brace_report(src):
    """Retorna (delta, abertos, fechados_a_vazio) com numeros de linha."""
    depth = 0
    line = 1
    i, n = 0, len(src)
    line_c = block_c = False
    open_stack = []      # linhas de '{' nao fechados
    stray = []           # linhas de '}' sem '{' correspondente

    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""

        if c == "\n":
            line += 1

        if line_c:
            if c == "\n":
                line_c = False
            i += 1
            continue
        if block_c:
            if c == "*" and nxt == "/":
                block_c = False
                i += 2
                continue
            i += 1
            continue

        # raw string: r"..." r#"..."# r'...' r##'...'##
        if c in "rR" and (i == 0 or not re.match(r"\w", src[i - 1])):
            m = re.match(r"[rR]#+['\"]", src[i:])
            if m:
                quote = m.group(0)[-1]
                hashes = len(m.group(0)) - 2
                end = src.find(quote + "#" * hashes, i + len(m.group(0)))
                if end >= 0:
                    line += src.count("\n", i, end)
                    i = end + len(quote) + hashes + 1
                    continue
                m = None
            if m is None and c == "'":
                pass  # nao era raw string; cai no tratamento comum

        # lifetime ('static, 'a) nao e char literal
        if c == "'" and re.match(r"'[A-Za-z_]\w*(?!')", src[i:]):
            i += 1
            continue

        # string normal ou char literal
        if c == '"' or c == "'":
            q = c
            j = i + 1
            while j < n:
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == q:
                    break
                j += 1
            line += src.count("\n", i, min(j + 1, n))
            i = j + 1
            continue

        # comentarios
        if c == "/" and nxt == "/":
            line_c = True
            i += 2
            continue
        if c == "/" and nxt == "*":
            block_c = True
            i += 2
            continue

        if c == "{":
            depth += 1
            open_stack.append(line)
        elif c == "}":
            depth -= 1
            if open_stack:
                open_stack.pop()
            else:
                stray.append(line)
        i += 1

    return depth, open_stack[-3:], stray[-3:]


def _brace_delta(src):
    """Compatibilidade: profundidade de chaves (best-effort, uso diagnostico)."""
    return _brace_report(src)[0]


def _write_rs(path, src, baseline):
    """Grava um .rs e, se o balanceamento mudou, AVISA (nao aborta)."""
    delta, abertos, vagabundos = _brace_report(src)
    if delta != baseline:
        print("AVISO: %s balanceamento mudou (antes=%d, depois=%d) - "
              "checador best-effort, possivel falso positivo" % (path, baseline, delta))
        if abertos:
            print("AVISO: chaves '{' possivelmente nao fechadas nas linhas: %s"
                  % ", ".join(str(x) for x in abertos))
        if vagabundos:
            print("AVISO: '}' sem '{' nas linhas: %s"
                  % ", ".join(str(x) for x in vagabundos))
    _write(path, src)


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
    src = _read(path)
    base = _brace_delta(src) if path.endswith(".rs") else 0
    total = 0
    for pattern, replacement in patterns:
        src, count = re.subn(pattern, replacement, src, flags=re.S)
        total += count
    if total == 0:
        if required:
            sys.exit("::error::nada substituido em %s" % path)
        print("AVISO: nada substituido em %s" % path)
        return 0
    if path.endswith(".rs"):
        _write_rs(path, src, base)
    else:
        _write(path, src)
    print("  %d substituicoes em %s" % (total, path))
    return total


def _fail_context(path, needle, what):
    ctx = [ln for ln in _read(path).splitlines() if needle in ln][:6]
    sys.exit("::error::%s nao encontrado em %s\nOcorrencias:\n%s"
             % (what, path, "\n".join(ctx)))


# ------------------------------------------------------------------ patches

def patch_statics(path):
    """Preenche os maps de configuracao na declaracao dos statics."""
    src = _read(path)
    base = _brace_delta(src)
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
    _write_rs(path, src, base)
    print("statics aplicados em", path)


def patch_app_name(path=CFG):
    """Titulo da janela, tray e strings de interface."""
    rewrite(path, [
        (r'pub static ref APP_NAME: RwLock<String> = RwLock::new\("RustDesk"\.to_owned\(\)\);',
         'pub static ref APP_NAME: RwLock<String> = RwLock::new("%s".to_owned());' % COMPANY),
    ], required=True)


def patch_password(path):
    """Mantem a senha one-time estavel durante todo o processo."""
    src = _read(path)
    base = _brace_delta(src)
    pattern = re.compile(r"pub fn update_temporary_password\(\)\s*\{[^}]*\}")
    if not pattern.search(src):
        sys.exit("::error::update_temporary_password nao encontrado em %s" % path)
    src = pattern.sub(
        "pub fn update_temporary_password() {\n"
        "    // no-op: a senha permanece a mesma enquanto o app esta aberto\n"
        "}", src, count=1)
    _write_rs(path, src, base)
    print("senha estabilizada em", path)


def patch_check_update(path):
    """Desativa a busca e o banner de nova versao."""
    if not os.path.isfile(path):
        print("AVISO: %s nao encontrado, pulando check_update" % path)
        return
    src = _read(path)
    new, n = re.subn(r"void checkUpdate\(\)\s*\{.*?\n\}",
                     "void checkUpdate() {\n  // no-op: atualizacao desativada\n}",
                     src, flags=re.S)
    if n:
        _write(path, new)
    print("  check_update -> %d substituicoes em %s" % (n, path))


def patch_resizable():
    """Mantem a janela redimensionavel: sem isso a title bar quebra X e arrasto."""
    rewrite(MAIN, [
        (r"setResizable\(\s*!bind\.isIncomingOnly\(\)\s*\)", "setResizable(true)"),
    ])
    rewrite(TAB_PAGE, [
        (r"setResizable\(\s*false\s*\)", "setResizable(true)"),
    ])


# ------------------------------------------------- permissoes da janela de aceite
#
# Arquitetura confirmada no codigo (RustDesk 1.5.3):
#
#   1) Connection::new decide os 8 campos via Self::permission() ->
#      is_permission_enabled_locally() -> Config::get_option().
#      OVERWRITE_SETTINGS e DEFAULT_SETTINGS garantem o valor inicial.
#
#   2) O botao manda Data::SwitchPermission para o handler, que faz
#      `conn.<campo> = enabled`. NAO passa pelo Config.
#
#   3) PROBLEMA: se a sessao cai e o controlador reconecta, nasce um NOVO
#      Connection com o campo de volta ao padrao. Os logs mostravam:
#
#        #635  Change permission file -> true                     <- clique ok
#        (queda de rede)
#        #636  file-transfer login: self.file=false allowed=false  <- negado
#
#   4) SOLUCAO: o handler grava a decisao em RUNTIME_PERMISSIONS (common.rs) e
#      o gate de file-transfer no login consulta esse mapa. Assim a decisao vale
#      para todas as reconexoes da mesma execucao do app.
#
#   Observacao: NAO mexemos em `fn permission`. Ha mais de uma funcao com esse
#   nome em connection.rs e o 1o parametro nao e a chave de permissao, entao
#   renomear/wrappar essa funcao quebra o build.


def patch_locked_permissions():
    """Guard em SwitchPermission: trava o que o perfil bloqueou, persiste o resto."""
    src = _read(COMMON)
    if "is_locked_runtime_permission" in src:
        print("  lock rust: helper ja aplicado, pulando")
    else:
        base = _brace_delta(src)
        m = re.search(r"^pub fn get_control_permission\(", src, re.M)
        if not m:
            _fail_context(COMMON, "get_control_permission", "get_control_permission")
        src = src[:m.start()] + HELPER_RUST + src[m.start():]
        _write_rs(COMMON, src, base)
        print("  lock rust: helper aplicado em", COMMON)

    s = _read(CONN)
    if PATCH_MARKER_LOCK in s:
        print("  lock rust: handler ja aplicado, pulando")
        return
    base = _brace_delta(s)
    pat = re.compile(r"^([ \t]*)ipc::Data::SwitchPermission\{name, enabled\} => \{\n", re.M)
    m = pat.search(s)
    if not m:
        _fail_context(CONN, "SwitchPermission", "branch SwitchPermission")
    ind = m.group(1) + "    "
    guard = (ind + '// ' + PATCH_MARKER_LOCK + '\n'
             + ind + 'if let Some(k) = crate::common::runtime_permission_key(&name) {\n'
             + ind + '    if crate::common::is_locked_runtime_permission(&name) {\n'
             + ind + '        log::info!("blocked change of locked permission: {}", name);\n'
             + ind + '        continue;\n'
             + ind + '    }\n'
             + ind + '    crate::common::set_runtime_permission(k, enabled);\n'
             + ind + '}\n')
    _write_rs(CONN, s[:m.end()] + guard + s[m.end():], base)
    print("  lock rust: handler aplicado em", CONN)


def patch_file_login():
    """Gate de file-transfer no login respeita a decisao da janela de aceite.

    O regex captura `Self::permission(...)` ja com o parente de fechamento da
    chamada; o `)` do `!(...)` vem do texto original que permanece depois do
    match. Por isso NAO adicionamos nenhum parente extra.
    """
    src = _read(CONN)
    if PATCH_MARKER in src:
        print("  file login: ja aplicado, pulando")
        return
    base = _brace_delta(src)
    pat = re.compile(r"([ \t]*)if !(Self::permission\(\s*keys::OPTION_ENABLE_FILE_TRANSFER,\s*"
                     r"&self\.control_permissions,\s*\))")
    m = pat.search(src)
    if not m:
        sys.exit("::error::checagem de file-transfer no login nao encontrada em %s" % CONN)
    ind = m.group(1)
    inner = ind + "    "
    out = [ind + '// ' + PATCH_MARKER + '\n']
    if DEBUG_FILE_LOG:
        out.append(inner + 'log::info!("file-transfer gate: self.file={} runtime={:?}",\n'
                   + inner + '       self.file, crate::common::get_runtime_permission(\n'
                   + inner + '           "enable-file-transfer"));\n')
    out.append(ind + 'if !(self.file\n')
    out.append(inner + '|| crate::common::get_runtime_permission("enable-file-transfer")\n')
    out.append(inner + '    .unwrap_or(false)\n')
    out.append(inner + '|| %s' % m.group(2))
    _write_rs(CONN, "".join(out) + src[m.end():], base)
    print("  file login aplicado em", CONN)


def patch_dart_lock():
    """Desabilita o clique dos botoes travados pelo perfil."""
    if not os.path.isfile(SERVER_PAGE):
        print("AVISO: %s nao encontrado, pulando trava visual" % SERVER_PAGE)
        return
    src = _read(SERVER_PAGE)
    if "canModifyNamed" in src:
        print("  trava visual: ja aplicada, pulando")
        return

    m = re.search(r"^(\s*)final canModifyPermission =\n\s*bind\.mainGetBuildinOption.*?;\n",
                  src, re.M | re.S)
    if not m:
        sys.exit("::error::canModifyPermission nao encontrado em %s" % SERVER_PAGE)
    ind = m.group(1)
    src = (src[:m.end()]
           + ind + '// Botoes travados pelo perfil: o tecnico nao pode desligar.\n'
           + ind + 'const lockedPermissions = <String>{'
           + ', '.join("'%s'" % n for n in LOCKED_UI) + '};\n'
           + ind + 'bool canModifyNamed(String name) =>\n'
           + ind + '    canModifyPermission && !lockedPermissions.contains(name);\n'
           + src[m.end():])

    # Cada `canModify:` pertence ao icone cujo `name:` aparece pouco antes.
    lines = src.splitlines(keepends=True)
    todo = []
    for i, ln in enumerate(lines):
        if "canModify: canModifyPermission" not in ln:
            continue
        name = None
        for j in range(i - 1, max(i - 20, -1), -1):   # so para tras
            mm = re.search(r'name:\s*"(\w+)"', lines[j])
            if mm:
                name = mm.group(1)
                break
        if name is None:
            sys.exit("::error::canModify na linha %d sem `name:` correspondente" % (i + 1))
        todo.append((i, name))

    if len(todo) != 10:
        sys.exit("::error::esperados 10 botoes na janela de aceite, encontrados %d"
                 % len(todo))

    for i, name in todo:
        lines[i] = lines[i].replace("canModify: canModifyPermission",
                                    'canModify: canModifyNamed("%s")' % name)
    _write(SERVER_PAGE, "".join(lines))
    print("  trava visual -> %d botoes em %s" % (len(todo), SERVER_PAGE))


def patch_icons():
    """Aplica o icone personalizado (Windows e Linux)."""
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

    # build.py copia este para usr/share/icons/hicolor/256x256/apps/rustdesk.png
    for target in ("res/128x128@2x.png",):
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
    files = [p for p in glob.glob("**/*.desktop", recursive=True)
             if not p.startswith(("target/", "./target/", "build/", "./build/"))]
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
    for path in glob.glob("flutter/android/app/src/main/res/values*/strings.xml"):
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        new = re.sub(r'(<string name="app_name">)[^<]*(</string>)',
                     r"\g<1>%s\g<2>" % COMPANY, text)
        if new != text:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(new)
            print("  android label ->", path)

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
            for name in ("ic_launcher.png", "ic_launcher_round.png",
                         "ic_launcher_foreground.png"):
                target = os.path.join(base, name)
                if os.path.isfile(target):
                    icon.resize((size, size), Image.LANCZOS).save(target)
                    print("  android ico ->", target)
    except ImportError:
        print("AVISO: Pillow indisponivel, icone android nao gerado")


# -------------------------------------------------------------------- main

print("=== customizar_cliente: perfil %s ===" % profile)
patch_statics(CFG)
patch_app_name()
patch_password(PWD)
patch_check_update(DART)
patch_resizable()
patch_locked_permissions()      # helper common.rs + guard/persistencia no handler
patch_file_login()              # gate cirurgico, consulta RUNTIME_PERMISSIONS
patch_icons()
patch_display_name()
patch_desktop_files()
patch_android()
if profile == "client-incoming":
    patch_dart_lock()
print("=== concluido ===")
