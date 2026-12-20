"""Password-encrypted, portable project secrets vault."""
from __future__ import annotations
import argparse, base64, getpass, json, os, re, sys, tempfile
from pathlib import Path
from typing import Mapping
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

VERSION=1
AAD=b"zaqora-project-secrets-v1"
SALT_SIZE=16
NONCE_SIZE=12
ALLOWED_KEYS=frozenset({
 "ZAQORA_BOT_TOKEN","ADMIN_ID","TD_API_KEY","TWELVE_DATA_API_KEY",
 "GEMINI_API_KEY","GEMINI_MODEL","GOLD_BOT_TOKEN","QAWI_BOT_TOKEN",
 "GOLD_SIGNAL_DB_PATH","QAWI_SIGNAL_DB_PATH","SIGNAL_DB_PATH",
 "GOLD_RUNTIME_DATA_DIR","QAWI_RUNTIME_DATA_DIR",
 "UNIFIED_DRY_RUN","RISK_MAX_DAILY_DRAWDOWN_PCT","RISK_COSTS_JSON",
 "GOLD_RISK_MAX_DAILY_DRAWDOWN_PCT","GOLD_RISK_COSTS_JSON",
 "QAWI_RISK_MAX_DAILY_DRAWDOWN_PCT","QAWI_RISK_COSTS_JSON",
 "GOLD_AI_SHADOW_ENABLED","QAWI_AI_SHADOW_ENABLED","AI_SHADOW_ENABLED",
 "GOLD_AUTO_SCANNER_ENABLED","GOLD_BROADCAST_ENABLED",
})
class VaultError(ValueError): pass

def _derive(passphrase: str, salt: bytes) -> bytes:
 if len(passphrase)<20: raise VaultError("Passphrase must contain at least 20 characters.")
 return Scrypt(salt=salt,length=32,n=2**15,r=8,p=1).derive(passphrase.encode("utf-8"))

def validate(values: Mapping[str,str]) -> dict[str,str]:
 clean={}
 for key,value in values.items():
  if key not in ALLOWED_KEYS: raise VaultError(f"Unsupported environment key: {key}")
  if not isinstance(value,str) or any(c in value for c in ("\x00","\n","\r")):
   raise VaultError(f"Invalid value for {key}")
  if value: clean[key]=value
 return clean

def encrypt_values(values: Mapping[str,str],passphrase: str) -> bytes:
 clean=validate(values); salt=os.urandom(16); nonce=os.urandom(12)
 ciphertext=AESGCM(_derive(passphrase,salt)).encrypt(nonce,json.dumps(clean,sort_keys=True).encode(),AAD)
 payload={"version":VERSION,"kdf":"scrypt","cipher":"AES-256-GCM",
  "salt":base64.b64encode(salt).decode(),"nonce":base64.b64encode(nonce).decode(),
  "ciphertext":base64.b64encode(ciphertext).decode()}
 return (json.dumps(payload,sort_keys=True,indent=2)+"\n").encode()

def decrypt_values(blob: bytes,passphrase: str) -> dict[str,str]:
 try:
  p=json.loads(blob.decode())
  if p.get("version")!=VERSION or p.get("kdf")!="scrypt" or p.get("cipher")!="AES-256-GCM":
   raise VaultError("Unsupported vault format.")
  salt=base64.b64decode(p["salt"],validate=True); nonce=base64.b64decode(p["nonce"],validate=True)
  if len(salt)!=16 or len(nonce)!=12: raise VaultError("Invalid vault parameters.")
  plain=AESGCM(_derive(passphrase,salt)).decrypt(nonce,base64.b64decode(p["ciphertext"],validate=True),AAD)
  values=json.loads(plain.decode())
  if not isinstance(values,dict) or not all(isinstance(k,str) and isinstance(v,str) for k,v in values.items()):
   raise VaultError("Invalid vault contents.")
  return validate(values)
 except VaultError: raise
 except Exception as exc: raise VaultError("Cannot decrypt vault: wrong passphrase or damaged file.") from exc

def parse_env(text: str) -> dict[str,str]:
 values={}
 for raw in text.splitlines():
  line=raw.strip()
  if not line or line.startswith("#"): continue
  if line.startswith("export "): line=line[7:].lstrip()
  if "=" not in line: continue
  key,value=line.split("=",1); key=key.strip()
  if key not in ALLOWED_KEYS: continue
  value=value.strip()
  if len(value)>=2 and value[0]==value[-1] and value[0] in ("'",'"'): value=value[1:-1]
  if value: values[key]=value
 return validate(values)

def _atomic_write(path: Path,data: bytes,private=False):
 path.parent.mkdir(parents=True,exist_ok=True)
 fd,name=tempfile.mkstemp(prefix="."+path.name+".",dir=str(path.parent))
 try:
  with os.fdopen(fd,"wb") as f: f.write(data); f.flush(); os.fsync(f.fileno())
  os.replace(name,path)
  if private and os.name=="posix": path.chmod(0o600)
 finally:
  try: os.unlink(name)
  except FileNotFoundError: pass

def import_env(env_path: Path,vault_path: Path,passphrase: str,old_passphrase: str|None=None):
 imported=parse_env(env_path.read_text(encoding="utf-8"))
 if not imported: raise VaultError("No non-empty supported settings were found.")
 if vault_path.exists():
  old=decrypt_values(vault_path.read_bytes(),old_passphrase or passphrase); old.update(imported); imported=old
 _atomic_write(vault_path,encrypt_values(imported,passphrase),private=True)
 return sorted(imported)

def export_env(vault_path: Path,template_path: Path,output_path: Path,passphrase: str):
 values=decrypt_values(vault_path.read_bytes(),passphrase); seen=set(); lines=[]
 for raw in template_path.read_text(encoding="utf-8").splitlines():
  m=re.match(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)(\s*)=(.*)$",raw)
  if m and m.group(2) in ALLOWED_KEYS:
   key=m.group(2); seen.add(key); lines.append(f"{m.group(1)}{key}{m.group(3)}={values.get(key,m.group(4).strip())}")
  else: lines.append(raw)
 for key in sorted(values.keys()-seen): lines.append(f"{key}={values[key]}")
 _atomic_write(output_path,("\n".join(lines).rstrip()+"\n").encode(),private=True)
 return sorted(values)

def _password(confirm=False):
 p=getpass.getpass("Vault passphrase (not stored): ")
 if confirm and p!=getpass.getpass("Repeat passphrase: "): raise VaultError("Passphrases do not match.")
 if len(p)<20: raise VaultError("Passphrase must contain at least 20 characters.")
 return p

def main(argv=None):
 parser=argparse.ArgumentParser(description="Manage Zaqora's encrypted project secrets.")
 parser.add_argument("--vault",type=Path,default=Path(".secrets.vault"))
 sub=parser.add_subparsers(dest="command",required=True)
 imp=sub.add_parser("import-env"); imp.add_argument("--env-file",type=Path,default=Path(".env"))
 exp=sub.add_parser("export-env"); exp.add_argument("--template",type=Path,default=Path(".env.example")); exp.add_argument("--output",type=Path,default=Path(".env"))
 sub.add_parser("list")
 a=parser.parse_args(argv)
 try:
  if a.command=="import-env":
   if a.vault.exists():
    old=_password(); new=_password(); keys=import_env(a.env_file,a.vault,new,old)
   else: keys=import_env(a.env_file,a.vault,_password(True))
   print("Encrypted keys saved: "+", ".join(keys))
  elif a.command=="export-env":
   keys=export_env(a.vault,a.template,a.output,_password())
   print(f"Restored {len(keys)} setting(s) to {a.output}; values were not displayed.")
  else:
   values=decrypt_values(a.vault.read_bytes(),_password())
   print("Stored keys: "+(", ".join(sorted(values)) if values else "(none)"))
  return 0
 except (OSError,VaultError) as exc:
  print(f"Secrets vault error: {exc}",file=sys.stderr); return 2

if __name__=="__main__": raise SystemExit(main())
