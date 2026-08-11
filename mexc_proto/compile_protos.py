import os
import subprocess
import sys

proto_dir = os.path.dirname(os.path.abspath(__file__))
os.chdir(proto_dir)

files = [f for f in os.listdir('.') if f.endswith('.proto')]
print(f"Compiling {len(files)} proto files...")

cmd = [
    sys.executable, "-m", "grpc_tools.protoc",
    "-I.",
    "--python_out=.",
] + files

try:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 0:
        print("Success!")
    else:
        print("Error during compilation:")
        print(result.stdout)
        print(result.stderr)
except Exception as e:
    print(f"Failed to run protoc: {e}")
