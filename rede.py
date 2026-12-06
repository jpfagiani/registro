"""Configure access from a Debian IPv4 network."""
<<<<<<< HEAD
import argparse
=======
>>>>>>> feaddcdc71bf8e9629053d253bb6e344b9c38c5b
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


<<<<<<< HEAD
def active_devices():
    return [item for item in json.loads(run("ip", "-j", "-4", "addr", "show"))
            if "LOOPBACK" not in item["flags"] and "UP" in item["flags"]]


def current_addresses(device):
    return [ip.IPv4Interface(f"{addr['local']}/{addr['prefixlen']}")
            for addr in device.get("addr_info", []) if addr["scope"] == "global"]


def validate_port(interface, port):
    if not 1024 <= port <= 65535 or port in (8080, 8189, 8443):
        raise ValueError("Use uma porta de 1024 a 65535 diferente de 8080, 8189 e 8443.")
    existing = SITE.read_text() if SITE.exists() else ""
    same_site = (f"    listen {interface.ip}:{port} ssl;" in existing
                 and LINK.is_symlink() and LINK.resolve() == SITE)
    if run("ss", "-H", "-ltn", "sport", "=", f":{port}") and not same_site:
        raise ValueError(f"A porta {port} já está em uso. Escolha outra.")
    return interface, port


def use_current_ip(address, port):
    for device in active_devices():
        for interface in current_addresses(device):
            if interface.ip == address:
                return validate_port(interface, port)
    raise ValueError(f"{address} não está ativo em uma interface da rede local.")


def details(port_default=8091):
    devices = active_devices()
=======
def details():
    devices = [item for item in json.loads(run("ip", "-j", "-4", "addr", "show"))
               if "LOOPBACK" not in item["flags"] and "UP" in item["flags"]]
>>>>>>> feaddcdc71bf8e9629053d253bb6e344b9c38c5b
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
<<<<<<< HEAD
    configured = current_addresses(device)
    if configured:
        while True:
            mode = ask("1 = usar o IPv4 atual; 2 = configurar IPv4 fixo", "1")
            if mode == "1":
                address = ip.IPv4Address(ask("IPv4 ativo para publicar o HTTPS", str(configured[0].ip)))
                interface = next((item for item in configured if item.ip == address), None)
                if interface is None:
                    raise ValueError("O IPv4 informado não está ativo na placa selecionada.")
                return validate_port(interface, int(ask("Porta HTTPS", str(port_default))))
            if mode == "2":
                break
            print("Digite 1 ou 2.")
=======
>>>>>>> feaddcdc71bf8e9629053d253bb6e344b9c38c5b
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
<<<<<<< HEAD
    port = int(ask("Porta HTTPS", str(port_default)))
    validate_port(interface, port)
=======
    port = int(ask("Porta HTTPS", "8091"))
    if not 1024 <= port <= 65535 or port in (8080, 8189, 8443):
        raise ValueError("Use uma porta de 1024 a 65535 diferente de 8080, 8189 e 8443.")
    existing = SITE.read_text() if SITE.exists() else ""
    same_site = f"    listen {address}:{port} ssl;" in existing and LINK.is_symlink() and LINK.resolve() == SITE
    if run("ss", "-H", "-ltn", "sport", "=", f":{port}") and not same_site:
        raise ValueError(f"A porta {port} já está em uso. Escolha outra.")
>>>>>>> feaddcdc71bf8e9629053d253bb6e344b9c38c5b
    if not original or original["prefixlen"] != interface.network.prefixlen or dns or gateway != current_gateway:
        configure_network(device["ifname"], interface, gateway, dns)
    return interface, port


def configure_network(device, interface, gateway, dns):
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        raise ValueError("Para alterar a configuração da placa, use o console do Debian.")
    profile = next((line.split(":", 1)[0] for line in run("nmcli", "-t", "-f", "UUID,DEVICE", "connection", "show", "--active").splitlines() if line.split(":", 1)[-1] == device), "") if shutil.which("nmcli") else ""
    if not profile:
        return configure_ifupdown(device, interface, gateway, dns)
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


def ifupdown_config(original, device, interface, gateway, dns):
    lines = original.splitlines(keepends=True)
    pattern = re.compile(r"^\s*iface\s+" + re.escape(device) + r"\s+inet\s+(?:dhcp|static)\s*(?:#.*)?$")
    matches = [i for i, line in enumerate(lines) if pattern.fullmatch(line.strip())]
    if len(matches) != 1:
        raise ValueError("A placa precisa ter uma única seção IPv4 DHCP ou estática em /etc/network/interfaces.")
    start = matches[0]
    end = start + 1
    directive = re.compile(r"\s*(?:iface|auto|allow-\S+|source|source-directory|mapping)(?:\s|$)")
    while end < len(lines) and not directive.match(lines[end]):
        end += 1
    settings = [f"iface {device} inet static\n", f"    address {interface.ip}\n",
                f"    netmask {interface.network.netmask}\n"]
    if gateway:
        settings.append(f"    gateway {gateway}\n")
    if dns:
        settings.append("    dns-nameservers " + " ".join(dns) + "\n")
    changed = {"address", "netmask", "gateway", "broadcast"}
    if dns:
        changed.add("dns-nameservers")
    stale = re.compile(r"\s*(?:" + "|".join(sorted(changed)) + r")(?:\s|$)")
    kept = [line for line in lines[start + 1:end] if not stale.match(line)]
    return "".join(lines[:start] + settings + kept + lines[end:])


def configure_ifupdown(device, interface, gateway, dns):
    if not all(shutil.which(command) for command in ("ifquery", "ifup", "ifdown")):
        raise ValueError("Configure a placa no gerenciador de rede ativo e execute novamente. O assistente suporta NetworkManager e ifupdown.")
    config = Path("/etc/network/interfaces")
    if config.is_symlink() or not config.is_file():
        raise ValueError("A configuração principal do ifupdown não é um arquivo comum.")
    run("ifquery", device)
    original = config.read_text()
    updated = ifupdown_config(original, device, interface, gateway, dns)
    resolver = Path("/etc/resolv.conf")
    resolved = bool(dns) and not Path("/etc/network/if-up.d/000resolvconf").is_file()
    if resolved and (resolver.is_symlink() or not resolver.is_file()):
        raise ValueError("O DNS é gerenciado por outro serviço. Configure o DNS nesse serviço e deixe o campo DNS em branco aqui.")
    original_dns = resolver.read_text() if resolved else ""
    updated_dns = "".join(f"nameserver {value}\n" for value in dns)
    updated_dns += "".join(line for line in original_dns.splitlines(keepends=True)
                           if not re.match(r"\s*nameserver\s", line))
    if ask(f"Aplicar endereço fixo {interface} em {device} pelo ifupdown? Digite SIM") != "SIM":
        raise ValueError("Alteração de rede cancelada.")
    saved = Path(tempfile.mkdtemp(prefix="painel-rede.", dir="/var/backups"))
    shutil.copy2(config, saved / "interfaces")
    if resolved:
        shutil.copy2(resolver, saved / "resolv.conf")
    print(f"Configuração anterior da rede: {saved}", flush=True)
    try:
        run("ifdown", device)
        config.write_text(updated)
        run("ifup", device)
        addresses = json.loads(run("ip", "-j", "-4", "addr", "show", "dev", device))[0]["addr_info"]
        if not any(row["local"] == str(interface.ip) and row["prefixlen"] == interface.network.prefixlen for row in addresses):
            raise ValueError("O IP solicitado não ficou ativo na interface.")
        if resolved:
            resolver.write_text(updated_dns)
    except BaseException:
        subprocess.run(["ifdown", device], check=False)
        shutil.copy2(saved / "interfaces", config)
        subprocess.run(["ifup", device], check=False)
        if resolved:
            shutil.copy2(saved / "resolv.conf", resolver)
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
<<<<<<< HEAD
    previous = SITE.read_bytes() if SITE.exists() else None
    if LINK.exists() or LINK.is_symlink():
        if not LINK.is_symlink() or LINK.resolve() != SITE:
            raise ValueError("O site habilitado do painel não aponta para a configuração esperada.")
        if previous is None:
            LINK.unlink()
    added = not LINK.is_symlink()
=======
>>>>>>> feaddcdc71bf8e9629053d253bb6e344b9c38c5b
    ca, cert, key = certificates(address)
    template = Path(__file__).with_name("painel-registros.nginx.conf").read_text()
    config = (template.replace("@IP@", str(address)).replace("@PORT@", str(port))
              .replace("@NETWORK@", str(interface.network)).replace("@CERT@", str(cert))
              .replace("@KEY@", str(key)))
<<<<<<< HEAD
=======
    previous = SITE.read_bytes() if SITE.exists() else None
    if (LINK.exists() or LINK.is_symlink()) and (not LINK.is_symlink() or LINK.resolve() != SITE):
        raise ValueError("O site habilitado do painel não aponta para a configuração esperada.")
    added = not LINK.is_symlink()
>>>>>>> feaddcdc71bf8e9629053d253bb6e344b9c38c5b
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
<<<<<<< HEAD
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--usar-ip-atual", type=ip.IPv4Address,
                        help="Publica o HTTPS em um IPv4 já ativo, sem alterar a rede.")
    parser.add_argument("--porta", type=int, default=8091, help="Porta HTTPS (padrão: 8091).")
    options = parser.parse_args()
    try:
        settings = (use_current_ip(options.usar_ip_atual, options.porta)
                    if options.usar_ip_atual else details(options.porta))
        publish(*settings)
    except (ValueError, OSError, subprocess.CalledProcessError, EOFError) as error:
=======
    try:
        publish(*details())
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
>>>>>>> feaddcdc71bf8e9629053d253bb6e344b9c38c5b
        raise SystemExit(f"Configuração de acesso interrompida: {error}") from error
