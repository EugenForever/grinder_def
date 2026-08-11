import os
import re
import json
from collections import defaultdict

scan_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

patterns = {
    "Sync_HTTP (requests)": re.compile(r'\brequests\.(get|post|put|delete|request)\b'),
    "Blocking_Sleep (time.sleep)": re.compile(r'\btime\.sleep\s*\('),
    "Thread_Usage (threading.Thread)": re.compile(r'\bthreading\.Thread\b'),
    "Process_Spawning (subprocess)": re.compile(r'\bsubprocess\.(Popen|run|call)\b'),
    "IPC_Text_Reads (sys.stdin)": re.compile(r'\bsys\.stdin\.(read|readline)\b'),
    "Heavy_JSON_Parsing (json.loads)": re.compile(r'\bjson\.loads\b'),
    "Global_State (global)": re.compile(r'\bglobal\s+[a-zA-Z_]'),
    "Error_Swallowing (except Exception)": re.compile(r'except\s+Exception\s*(?:as\s+\w+)?\s*:'),
    "Infinite_Loops (while True)": re.compile(r'while\s+True\s*:'),
    "UI_Repaint (update/repaint)": re.compile(r'\.(update|repaint)\s*\(\)'),
    "UI_App_Process (QApplication)": re.compile(r'\bQApplication\b'),
    "UI_Tkinter (Tk)": re.compile(r'\bTkinter\b|\btk\.(Tk|Toplevel)\b', re.IGNORECASE)
}

results = defaultdict(list)
total_lines = 0
total_files = 0

for root, _, files in os.walk(scan_dir):
    if "venv" in root or ".git" in root or "__pycache__" in root or "build_encrypted_dist.py" in root or "build_tmp" in root or "tmp" in root or "dist_release" in root:
        continue
    for file in files:
        if file.endswith(".py"):
            filepath = os.path.join(root, file)
            total_files += 1
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    for line_num, line in enumerate(f, 1):
                        total_lines += 1
                        for key, pattern in patterns.items():
                            if pattern.search(line):
                                rel_path = os.path.relpath(filepath, scan_dir)
                                results[key].append(f"{rel_path}:{line_num}")
            except Exception as e:
                pass

summary = {
    "total_files": total_files,
    "total_lines": total_lines,
    "findings": {k: len(v) for k, v in results.items()},
    "details": results
}

with open(os.path.join(scan_dir, 'tmp', 'audit_report.json'), 'w', encoding='utf-8') as f:
    json.dump(summary, f, indent=2, ensure_ascii=False)

print(f"Audit complete. Scanned {total_files} files, {total_lines} lines.")
