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

# -------------------------------------------------------------------- paths

CFG = "libs/hbb_common/src/config.rs"
PWD = "libs/hbb_common/src/password_security.rs"
COMMON = "src/common.rs"
CONN = "src/server/connection.rs"
DART = "flutter/lib/common.dart"
MAIN = "flutter/lib/main.dart"
TAB_PAGE = "flutter/lib/desktop/pages/desktop_tab_page.dart"
SERVER_PAGE = "flutter/lib/desktop/pages/server_page.dart"

# Marcadores de ancora. O workflow procura por eles (busca literal) para
# confirmar que cada patch entrou.
PATCH_MARKER_LOCK = "PATCH-CUSTOM:locked-permission"
PATCH_MARKER_FILE_GRANT = "PATCH-CUSTOM:file-grant"
FILE_GRANT_ANCHOR = "static ref FILE_TRANSFER_GRANTS"

# ------------------------------------------------------------------ blocos Rust
#
# FILE_GRANT_RUST: tabela de concessoes de file-transfer por peer + guarda RAII
# que a remove quando a conexao que a concedeu encerra.
#
# Por que existe: a janela de transferencia de arquivos abre uma SEGUNDA conexao
# para o mesmo peer. O toggle da janela de aceite seta `conn.file` apenas no
# objeto Connection da sessao principal; a nova conexao re-executa
# Self::permission() (que le so o Config) e rejeita. Esta tabela leva a
# decisao do toggle ate a nova conexao.

FILE_GRANT_RUST = '''// ---- PATCH-CUSTOM:file-grant -------------------------------------------------
// A janela de transferencia de arquivos abre uma SEGUNDA conexao para o mesmo
// peer. A permissao ligada pelo tecnico na janela de aceite existe apenas no
// objeto Connection da sessao principal, entao a nova conexao a rejeitaria.
// Esta tabela leva a concessao ate o peer; a guarda abaixo a remove quando a
// conexao que a concedeu encerra.
lazy_static::lazy_static! {
    static ref FILE_TRANSFER_GRANTS:
        std::sync::Mutex<std::collections::HashMap<String, bool>> =
        std::sync::Mutex::new(std::collections::HashMap::new());
}

/// Peer id sem o sufixo "@servidor" (presente em conexoes entre servidores).
fn file_grant_key(my_id: &str) -> String {
    my_id.split('@').next().unwrap_or(my_id).to_owned()
}

fn file_grant_is(my_id: &str) -> bool {
    let k = file_grant_key(my_id);
    if k.is_empty() {
        return false;
    }
    FILE_TRANSFER_GRANTS.lock().unwrap().contains_key(&k)
}

fn file_grant_set(my_id: &str, granted: bool) {
    let k = file_grant_key(my_id);
    if k.is_empty() {
        return;
    }
    let mut lock = FILE_TRANSFER_GRANTS.lock().unwrap();
    if granted {
        lock.insert(k, true);
    } else {
        lock.remove(&k);
    }
}

/// Remove a concessao do peer quando a conexao que a concedeu encerra.
pub struct FileGrantGuard(Option<String>);

impl FileGrantGuard {
    pub fn new(my_id: &str) -> Self {
        Self(Some(file_grant_key(my_id)))
    }
}

impl Drop for FileGrantGuard {
    fn drop(&mut self) {
        if let Some(k) = self.0.take() {
            FILE_TRANSFER_GRANTS.lock().unwrap().remove(&k);
        }
    }
}
// ---- fim PATCH-CUSTOM:file-grant --------------------------------------------
'''

# ------------------------------------------------------------------ politicas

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

HELPER_RUST = ( 
    '// PATCH-CUSTOM:locked-permission (common.rs)\n' 
    '/// Nome usado na UI (cmSwitchPermission) -> chave de configuracao.\n'
    'fn runtime_permission_key(name: &str) -> Option<&\'static str> {\n'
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
    # ---- CASO QUEIRA TRAVAR AS OPCOES DE PERMISSOES CLIcadas PELO CLIENTE ----
    # "enable-perm-change-in-accept-window": "N",
    # --------------------------------------------------------------------------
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
    total = 0
    for pattern, replacement in patterns:
        src, count = re.subn(pattern, replacement, src, flags=re.S)
        total += count
    if total == 0:
        if required:
            sys.exit("::error::nada substituido em %s" % path)
        print("AVISO: nada substituido em %s" % path)
        return 0
    _write(path, src)
    print("  %d substituicoes em %s" % (total, path))
    return total


def _fail_context(path, needle, what):
    ctx = [ln for ln in _read(path).splitlines() if needle in ln][:6]
    sys.exit("::error::%s nao encontrado em %s\nOcorrencias:\n%s"
             % (what, path, "\n".join(ctx)))


def _dump_around(path, needle, quantas=20):
    """Imprime o trecho real do arquivo ao redor de `needle`, com numeros."""
    lines = _read(path).splitlines()
    print("::error::trecho real ao redor de %r em %s" % (needle, path))
    for i, ln in enumerate(lines):
        if needle in ln:
            for j in range(i, min(i + quantas, len(lines))):
                print("%5d| %s" % (j + 1, lines[j]))
            return


def _must_contain(src, needles, o_que):
    """Falha se qualquer needle nao estiver em src (patch incompleto)."""
    for needle in needles:
        if needle not in src:
            sys.exit("::error::%s incompleto, faltando: %s" % (o_que, needle))


# ------------------------------------------------------------------ patches

def patch_statics(path):
    """Preenche os maps de configuracao na declaracao dos statics."""
    src = _read(path)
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
    _write(path, src)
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
    pattern = re.compile(r"pub fn update_temporary_password\(\)\s*\{[^}]*\}")
    if not pattern.search(src):
        sys.exit("::error::update_temporary_password nao encontrado em %s" % path)
    src = pattern.sub(
        "pub fn update_temporary_password() {\n"
        "    // no-op: a senha permanece a mesma enquanto o app esta aberto\n"
        "}", src, count=1)
    _write(path, src)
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
#   Connection::new decide os 8 campos via Self::permission() ->
#   is_permission_enabled_locally() -> Config::get_option(). OVERWRITE_SETTINGS
#   e DEFAULT_SETTINGS ja garantem o valor inicial correto.
#
#   O botao manda Data::SwitchPermission para o handler, que tem branch para os
#   8 nomes e faz `conn.<campo> = enabled`. NAO passa pelo Config. Por isso o
#   LOCKED precisa de recusa explicita no handler.
#
#   file-transfer tem uma particularidade extra: a decisao e RE-LIDA no login da
#   conexao de file transfer (que e uma segunda conexao do mesmo peer), via
#   Self::permission(). Por isso patch_file_grant().

def patch_locked_permissions():
    """Recusa no Rust qualquer mudanca em permissao travada pelo perfil."""
    # --- helper em common.rs ---
    src = _read(COMMON)
    if "is_locked_runtime_permission" in src:
        print("  lock rust: helper ja aplicado, pulando")
    else:
        m = re.search(r"^pub fn get_control_permission\(", src, re.M)
        if not m:
            _fail_context(COMMON, "get_control_permission", "get_control_permission")
        src = src[:m.start()] + HELPER_RUST + src[m.start():]

        # O helper usa `config::OVERWRITE_SETTINGS`. Se common.rs nao trouxer
        # `config` no escopo, qualifica o caminho para nao quebrar o build.
        if not re.search(r"^\s*use\s+(hbb_common::)?\{?[^;]*\bconfig\b[^;]*;\s*$",
                         src, re.M):
            src = src.replace("config::OVERWRITE_SETTINGS",
                              "hbb_common::config::OVERWRITE_SETTINGS")
            print("  lock rust: caminho config:: qualificado")

        _write(COMMON, src)
        _must_contain(src, ["is_locked_runtime_permission",
                            "OVERWRITE_SETTINGS.read().unwrap().contains_key(k)"],
                      "lock rust (common.rs)")
        print("  lock rust: helper aplicado em", COMMON)

    # --- guard no handler SwitchPermission ---
    s = _read(CONN)
    if PATCH_MARKER_LOCK in s:
        print("  lock rust: handler ja aplicado, pulando")
        return
    pat = re.compile(r"^([ \t]*)ipc::Data::SwitchPermission\{name, enabled\} => \{\n",
                     re.M)
    m = pat.search(s)
    if not m:
        _dump_around(CONN, "ipc::Data::SwitchPermission", 8)
        sys.exit("::error::branch SwitchPermission nao encontrado em %s" % CONN)
    ind = m.group(1) + "    "
    guard = (ind + '// ' + PATCH_MARKER_LOCK + '\n'
             + ind + 'if crate::common::is_locked_runtime_permission(&name) {\n'
             + ind + '    log::info!("blocked change of locked permission: {}", name);\n'
             + ind + '    continue;\n'
             + ind + '}\n')
    s = s[:m.end()] + guard + s[m.end():]
    _write(CONN, s)
    _must_contain(s, [PATCH_MARKER_LOCK], "lock rust (handler)")
    print("  lock rust: handler aplicado em", CONN)


def patch_file_grant():
    """Propaga a permissao 'file' concedida na janela de aceite para as demais
    conexoes do mesmo peer (a janela de transferencia abre uma nova conexao).

    Altera src/server/connection.rs em 5 pontos:
      1. helper + tabela global (antes do #[derive] de ConnInner)
      2. campo 'file_grant' na struct Connection
      3. inicializacao 'file_grant: None' em Connection::new
      4. gravar a concessao no toggle da janela de aceite
      5. consultar a concessao na checagem de login do file transfer
    """
    src = _read(CONN)

    # Idempotencia: se ja aplicado, nao faz nada.
    if FILE_GRANT_ANCHOR in src:
        print("  file grant: ja aplicado, pulando")
        return

    # -------------------------------------------------- 1. helper + tabela ----
    # ConnInner e' precedido por #[derive(...)]. O bloco novo tem que entrar
    # ANTES dessa sequencia de atributos, para que o derive continue colado no
    # struct (inserir entre o meio colocar o atributo no lazy_static e o build
    # quebra com E0774/E0277).
    m = re.search(r"^pub struct ConnInner \{", src, re.M)
    if m is None:
        _fail_context(CONN, "pub struct ConnInner", "ConnInner")

    lines = src[:m.start()].rstrip("\n").split("\n")
    j = len(lines) - 1
    while j >= 0 and lines[j].lstrip().startswith("#"):
        j -= 1
    insert_at = j + 1

    src = ("\n".join(lines[:insert_at])
           + "\n"
           + FILE_GRANT_RUST
           + "\n"
           + "\n".join(lines[insert_at:])
           + "\n"
           + src[m.start():])
    print("  [1/5] helper + tabela aplicados")

    # ------------------------------------------- 2. campo na struct ----------
    # struct Connection { ... file: bool, restart: bool, ... }
    m = re.search(r"^([ \t]*)file: bool,\n[ \t]*restart: bool,\n", src, re.M)
    if m is None:
        _fail_context(CONN, "file: bool,", "campo file da struct Connection")
    ind = m.group(1)
    src = (src[:m.end()]
           + ind + "// " + PATCH_MARKER_FILE_GRANT + "\n"
           + ind + "file_grant: Option<FileGrantGuard>,\n"
           + src[m.end():])
    print("  [2/5] campo file_grant na struct")

    # ---------------------------------------- 3. inicializacao em new() ------
    m = re.search(r"^([ \t]*)file: Self::permission\("
                  r"keys::OPTION_ENABLE_FILE_TRANSFER, &control_permissions\),\n",
                  src, re.M)
    if m is None:
        _fail_context(CONN, "file: Self::permission",
                      "inicializacao de file em Connection::new")
    src = src[:m.end()] + m.group(1) + "file_grant: None,\n" + src[m.end():]
    print("  [3/5] file_grant: None em Connection::new")

    # ------------------------- 4. gravar a concessao no toggle da janela ----
    # } else if &name == "file" {
    #     conn.file = enabled;
    m = re.search(r"^([ \t]*)\} else if &name == \"file\" \{\n"
                  r"[ \t]*conn\.file = enabled;\n", src, re.M)
    if m is None:
        _dump_around(CONN, 'else if &name == "file"', 10)
        sys.exit("::error::branch file do SwitchPermission nao encontrada em %s" % CONN)
    ind = m.group(1) + "    "
    src = (src[:m.end()]
           + ind + "// " + PATCH_MARKER_FILE_GRANT + "\n"
           + ind + "file_grant_set(&conn.lr.my_id, enabled);\n"
           + ind + "if enabled {\n"
           + ind + "    conn.file_grant = Some(FileGrantGuard::new(&conn.lr.my_id));\n"
           + ind + "} else {\n"
           + ind + "    conn.file_grant = None;\n"
           + ind + "}\n"
           + src[m.end():])
    print("  [4/5] concessao gravada no toggle da janela de aceite")

    # --------------------------- 5. consultar a concessao no login -----------
    # Aceita `if !Self::permission(` e `if !(Self::permission(`.
    pat = re.compile(r"^([ \t]*)if !\(?Self::permission\(\s*"
                     r"keys::OPTION_ENABLE_FILE_TRANSFER,\s*"
                     r"&self\.control_permissions,\s*\)\)?\s*\{", re.M)
    m = pat.search(src)
    if m is None:
        # Fallback: procura a partir do ramo FileTransfer do match de login.
        arm = re.search(r"Some\(login_request::Union::FileTransfer\(ft\)\) => \{", src)
        if arm is None:
            _dump_around(CONN, "Union::FileTransfer(ft)", 20)
            sys.exit("::error::ramo FileTransfer nao encontrado em %s" % CONN)
        m = pat.search(src, arm.end())
    if m is None:
        _dump_around(CONN, "Union::FileTransfer(ft)", 20)
        sys.exit("::error::checagem de file-transfer no login nao encontrada em %s" % CONN)

    ind = m.group(1)
    block = (ind + "// " + PATCH_MARKER_FILE_GRANT + "\n"
             + ind + "let cfg_file = Self::permission(\n"
             + ind + "    keys::OPTION_ENABLE_FILE_TRANSFER,\n"
             + ind + "    &self.control_permissions);\n"
             + ind + "let granted = file_grant_is(&self.lr.my_id);\n"
             + ind + "log::info!(\n"
             + ind + "    \"file-transfer login: grant={} self.file={} config={} -> {}\",\n"
             + ind + "    granted, self.file, cfg_file, granted || self.file || cfg_file);\n"
             + ind + "if !(granted || self.file || cfg_file) {")
    src = src[:m.start()] + block + src[m.end():]
    print("  [5/5] concessao consultada no login")

    # ------------------------------------------------------------- gravar ----
    _write(CONN, src)

    # ------------------------------------------- verificacoes de integridade --
    _must_contain(src, [
        FILE_GRANT_ANCHOR,
        "pub struct FileGrantGuard(Option<String>);",
        "file_grant: Option<FileGrantGuard>,",
        "file_grant: None,",
        "file_grant_set(&conn.lr.my_id, enabled);",
        "if !(granted || self.file || cfg_file) {",
    ], "file grant")

    # O derive de ConnInner precisa continuar colado no struct.
    if not re.search(r"#\[derive\([^\)]*Default[^\)]*\)\]\s*\n(pub )?struct ConnInner \{",
                     src):
        sys.exit("::error::derive de ConnInner foi separado do struct")

    print("  file grant: OK (5 pontos aplicados em %s)" % CONN)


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
    src = "".join(lines)
    _write(SERVER_PAGE, src)
    _must_contain(src, ["canModifyNamed(\"file\")"], "trava visual")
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
patch_locked_permissions()
patch_file_grant()
patch_icons()
patch_display_name()
patch_desktop_files()
patch_android()
if profile == "client-incoming":
    patch_dart_lock()
print("=== concluido ===")
