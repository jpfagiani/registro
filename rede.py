"""Configure access from a Debian IPv4 network."""
import ipaddress as ip
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

SITE = Path("/etc/nginx/sites-available/painel-registros")
LINK = Path("/etc/nginx/sites-enabled/painel-registros")
TLS = Path("/etc/nginx/painel-registros-tls")


def run(*command):
    return subprocess.check_output(command, text=True).strip()


def ask(label, default=""):
    hint = f" [{default}]" if default else ""
    return input(f"{label}{hint}: ").strip() or default


def details():
    devices = [item for item in json.loads(run("ip", "-j", "-4", "addr", "show"))
               if "LOOPBACK" not in item["flags"] and "UP" in item["flags"]]
    if not devices:
        raise ValueError("Nenhuma interface de rede ativa foi encontrada.")
    for index, item in enumerate(devices, 1):
        addresses = ", ".join(f"{addr['local']}/{addr['prefixlen']}" for addr in item.get("addr_info", [])
                              if addr["scope"] == "global")
        print(f"{index}. {item['ifname']} — {addresses or 'sem IPv4'}")
    if len(devices) == 1:
        device = devices[0]
    else:
        while True:
            selected = ask("Escolha a placa pelo número da lista (ex.: 1)", "1")
            if selected.isascii() and selected.isdecimal() and len(selected) <= len(str(len(devices))):
                choice = int(selected)
                if 1 <= choice <= len(devices):
                    device = devices[choice - 1]
                    break
            print("Digite o número da placa. O IP será solicitado na próxima etapa.")
    print(f"Placa selecionada: {device['ifname']}")
    current = [addr for addr in device.get("addr_info", []) if addr["scope"] == "global"]
    address = ip.IPv4Address(ask("IP do servidor", current[0]["local"] if current else ""))
    original = next((addr for addr in current if addr["local"] == str(address)), None)
    prefix = ask("Máscara (ex.: 255.255.255.0 ou 24)", str(original["prefixlen"]) if original else "24")
    interface = ip.IPv4Interface(f"{address}/{prefix}")
    if address.is_loopback or address.is_unspecified or address.is_multicast or address.is_link_local:
        raise ValueError("Use um IPv4 da rede local.")
    if interface.network.prefixlen < 31 and address in (interface.network.network_address, interface.network.broadcast_address):
        raise ValueError("O endereço precisa identificar o servidor, não a rede ou o broadcast.")
    routes = ip_routes(device["ifname"])
    current_gateway = routes[0]["gateway"] if routes else ""
    default_gateway = current_gateway if current_gateway and ip.IPv4Address(current_gateway) in interface.network else ""
    gateway = ask("Gateway IPv4 (Enter usa o atual, se estiver na mesma rede)", default_gateway)
    if gateway:
        router = ip.IPv4Address(gateway)
        if (router not in interface.network or router == interface.ip
                or (interface.network.prefixlen < 31 and router in
                    (interface.network.network_address, interface.network.broadcast_address))):
            raise ValueError("Use o IP do roteador na mesma rede, diferente do IP do servidor.")
    dns = [str(ip.IPv4Address(value)) for value in re.split(r"[ ,]+", ask("DNS IPv4 (separe por espaço; Enter mantém o atual)")) if value]
    port = int(ask("Porta HTTPS", "8091"))
    if not 1024 <= port <= 65535 or port in (8080, 8189, 8443):
        raise ValueError("Use uma porta de 1024 a 65535 diferente de 8080, 8189 e 8443.")
    existing = SITE.read_text() if SITE.exists() else ""
    same_site = f"    listen {address}:{port} ssl;" in existing and LINK.is_symlink() and LINK.resolve() == SITE
    if run("ss", "-H", "-ltn", "sport", "=", f":{port}") and not same_site:
        raise ValueError(f"A porta {port} já está em uso. Escolha outra.")
    if not original or original["prefixlen"] != interface.network.prefixlen or dns or gateway != current_gateway:
        configure_network(device["ifname"], interface, gateway, dns)
    return interface, port


def configure_network(device, interface, gateway, dns):
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        raise ValueError("Para alterar a configuração da placa, use o console do Debian.")
    if not shutil.which("nmcli"):
        raise ValueError("Configure IP, máscara e DNS no gerenciador de rede do Debian e execute novamente. A configuração automática requer NetworkManager.")
    profile = next((line.split(":", 1)[0] for line in run("nmcli", "-t", "-f", "UUID,DEVICE", "connection", "show", "--active").splitlines() if line.split(":", 1)[-1] == device), "")
    if not profile or profile == "--":
        raise ValueError("A placa precisa ter um perfil ativo no NetworkManager.")
    if ask(f"Aplicar endereço fixo {interface} em {device}? Digite SIM") != "SIM":
        raise ValueError("Alteração de rede cancelada.")
    name = "painel-lan-" + uuid.uuid4().hex[:12]
    args = ["nmcli", "connection", "modify", "id", name, "connection.autoconnect", "no",
            "ipv4.method", "manual",
            "ipv4.addresses", str(interface), "ipv4.gateway", gateway]
    if not dns:
        current_dns = run("nmcli", "-g", "IP4.DNS", "device", "show", device)
        dns = [str(ip.IPv4Address(value)) for value in current_dns.splitlines() if value]
    args.extend(["ipv4.dns", ",".join(dns), "ipv4.ignore-auto-dns", "yes"])
    run("nmcli", "connection", "clone", "uuid", profile, name)
    try:
        run(*args)
        run("nmcli", "--wait", "30", "connection", "up", "id", name, "ifname", device)
        addresses = json.loads(run("ip", "-j", "-4", "addr", "show", "dev", device))[0]["addr_info"]
        if not any(item["local"] == str(interface.ip) and item["prefixlen"] == interface.network.prefixlen for item in addresses):
            raise ValueError("O IP solicitado não ficou ativo na interface.")
        run("nmcli", "connection", "modify", "id", name, "connection.autoconnect", "yes",
            "connection.autoconnect-priority", "999")
    except BaseException:
        subprocess.run(["nmcli", "--wait", "30", "connection", "up", "uuid", profile, "ifname", device], check=False)
        subprocess.run(["nmcli", "connection", "delete", "id", name], check=False)
        raise


def ip_routes(device):
    return [item for item in json.loads(run("ip", "-j", "-4", "route", "show", "default", "dev", device))
            if "gateway" in item]


def certificates(address):
    directory = TLS / str(address)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    ca, cert, key = (directory / name for name in ("ca.crt", "server.crt", "server.key"))
    if not all(item.is_file() for item in (ca, cert, key)):
        with tempfile.TemporaryDirectory(dir=directory) as temp:
            temp = Path(temp)
            root_key, root_cert = temp / "ca.key", temp / "ca.crt"
            server_key, server_cert = temp / "server.key", temp / "server.crt"
            request, extensions = temp / "request.csr", temp / "extensions"
            extensions.write_text(f"subjectAltName=IP:{address}\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n")
            run("openssl", "req", "-x509", "-nodes", "-newkey", "rsa:3072", "-days", "825",
                "-subj", "/CN=Painel de Registros - CA local", "-keyout", str(root_key), "-out", str(root_cert),
                "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
                "-addext", "keyUsage=critical,keyCertSign,cRLSign")
            run("openssl", "req", "-new", "-nodes", "-newkey", "rsa:2048", "-subj", f"/CN={address}",
                "-keyout", str(server_key), "-out", str(request))
            run("openssl", "x509", "-req", "-in", str(request), "-CA", str(root_cert), "-CAkey", str(root_key),
                "-CAcreateserial", "-days", "365", "-extfile", str(extensions), "-out", str(server_cert))
            for source, target in ((root_cert, ca), (server_cert, cert), (server_key, key)):
                source.replace(target)
    run("openssl", "verify", "-CAfile", str(ca), "-verify_ip", str(address), str(cert))
    return ca, cert, key


def publish(interface, port):
    address = interface.ip
    ca, cert, key = certificates(address)
    template = Path(__file__).with_name("painel-registros.nginx.conf").read_text()
    config = (template.replace("@IP@", str(address)).replace("@PORT@", str(port))
              .replace("@NETWORK@", str(interface.network)).replace("@CERT@", str(cert))
              .replace("@KEY@", str(key)))
    previous = SITE.read_bytes() if SITE.exists() else None
    if (LINK.exists() or LINK.is_symlink()) and (not LINK.is_symlink() or LINK.resolve() != SITE):
        raise ValueError("O site habilitado do painel não aponta para a configuração esperada.")
    added = not LINK.is_symlink()
    url = f"https://{address}:{port}"
    running = subprocess.run(["systemctl", "is-active", "--quiet", "nginx"]).returncode == 0
    try:
        SITE.write_text(config)
        if added:
            LINK.symlink_to(SITE)
        run("nginx", "-t")
        run("systemctl", "reload" if running else "start", "nginx")
        run("curl", "-fsS", "--noproxy", "*", "--max-time", "10", "--cacert", str(ca), url + "/healthz")
    except BaseException:
        if added:
            LINK.unlink(missing_ok=True)
        if previous is None:
            SITE.unlink(missing_ok=True)
        else:
            SITE.write_bytes(previous)
        subprocess.run(["systemctl", "reload" if running else "stop", "nginx"], check=False)
        raise
    print(f"Endereço para Windows: {url}")
    print(f"Certificado público da CA local: {ca}")
    print(run("openssl", "x509", "-in", str(ca), "-noout", "-fingerprint", "-sha256"))


if __name__ == "__main__":
    try:
        publish(*details())
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Configuração de acesso interrompida: {error}") from error
