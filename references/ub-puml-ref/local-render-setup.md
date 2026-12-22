# Local Rendering Environment Setup

Guide for configuring local PlantUML rendering when Java and/or plantuml.jar are missing.

## Prerequisites

| Component | Requirement |
|-----------|-------------|
| Java | JRE 11+ (OpenJDK recommended) |
| plantuml.jar | Latest release from PlantUML GitHub |

## Setup Steps

### 1. Install Java

**Ubuntu/Debian:**
```bash
sudo apt update && sudo apt install -y default-jre
```

**CentOS/RHEL/openEuler:**
```bash
sudo yum install -y java-17-openjdk
```

**Verify:**
```bash
java -version
```

### 2. Download plantuml.jar

```bash
mkdir -p ~/.local/share/plantuml
curl -fL -o ~/.local/share/plantuml/plantuml.jar \
  https://github.com/plantuml/plantuml/releases/latest/download/plantuml.jar
```

If GitHub is unreachable, try SourceForge mirror:
```bash
curl -fL -o ~/.local/share/plantuml/plantuml.jar \
  "https://sourceforge.net/projects/plantuml/files/plantuml.jar/download"
```

**Verify:**
```bash
file ~/.local/share/plantuml/plantuml.jar
# Should show: Zip archive data (JAR files are ZIP format)
```

### 3. Configure Environment Variable

Add to `~/.bashrc` (or `~/.zshrc`):
```bash
export PUML_JAR="$HOME/.local/share/plantuml/plantuml.jar"
```

Reload:
```bash
source ~/.bashrc
```

### 4. Verify

```bash
python3 skills/ub-puml/scripts/render_puml.py test.puml --jar "$PUML_JAR"
```

## Troubleshooting

| Issue | Fix |
|-------|-----|
| `java: command not found` | Install JRE, ensure `java` is in PATH |
| `plantuml.jar exited with code 1` | Check JAR integrity; re-download |
| Rendering timeout (>60s) | Large diagrams; increase timeout or simplify |
| `java` found but JAR missing | Set `PUML_JAR` env var or pass `--jar` explicitly |
