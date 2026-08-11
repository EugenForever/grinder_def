import os
import subprocess
import hashlib
import time

# Internal secrets that should be protected by Nuitka/PyArmor
INTERNAL_SECRET = "grinder-pro-v1-internal-secret"
HWID_SALT = "-grinder-pro-v1"
SERVER_URL = "http://136.111.171.221:8000" # VPS IP (hidden in compiled code)

def get_hwid():
    """Generates a unique HWID based on system hardware."""
    try:
        # Try wmic first (suppress stderr)
        try:
            cmd = "wmic baseboard get serialnumber"
            serial = subprocess.check_output(cmd, shell=True, stderr=subprocess.DEVNULL).decode().strip().split('\n')[-1].strip()
            cmd_cpu = "wmic cpu get processorid"
            cpuid = subprocess.check_output(cmd_cpu, shell=True, stderr=subprocess.DEVNULL).decode().strip().split('\n')[-1].strip()
        except:
            # Fallback to PowerShell
            cmd = 'powershell -command "Get-WmiObject Win32_BaseBoard | Select-Object -ExpandProperty SerialNumber"'
            serial = subprocess.check_output(cmd, shell=True, stderr=subprocess.DEVNULL).decode().strip()
            cmd_cpu = 'powershell -command "Get-WmiObject Win32_Processor | Select-Object -ExpandProperty ProcessorId"'
            cpuid = subprocess.check_output(cmd_cpu, shell=True, stderr=subprocess.DEVNULL).decode().strip()
            
        if not serial or not cpuid:
            raise Exception("Empty hardware info")
            
        combined = f"{serial}-{cpuid}{HWID_SALT}"
        return hashlib.sha256(combined.encode()).hexdigest()
    except Exception:
        import socket
        import uuid
        # Fallback to hostname + mac address
        return hashlib.sha256(f"{socket.gethostname()}-{uuid.getnode()}".encode()).hexdigest()

def get_signature(timestamp_str, hwid):
    """Creates a signature to prevent tampering with the check file."""
    data = f"{timestamp_str}:{hwid}:{INTERNAL_SECRET}"
    return hashlib.sha256(data.encode()).hexdigest()

def verify_offline_grace(check_file):
    """Verifies the offline grace period file and signature."""
    if not os.path.exists(check_file):
        return False
        
    try:
        with open(check_file, "r") as f:
            content = f.read().strip()
            if ":" not in content:
                return False
                
            timestamp_str, signature = content.split(":")
            timestamp = int(timestamp_str)
            hwid = get_hwid()
            
            # 1. Verify signature
            if get_signature(timestamp_str, hwid) != signature:
                print("⚠️ Warning: Offline check file tampering detected!")
                return False
                
            # 2. Check 24h grace period (86400 seconds)
            if time.time() - timestamp < 86400:
                remaining_h = (86400 - (time.time() - timestamp)) // 3600
                print(f"⚠️ Server unreachable. Using secure offline grace period. Remaining: {remaining_h:.1f}h")
                return True
    except Exception:
        pass
    return False
