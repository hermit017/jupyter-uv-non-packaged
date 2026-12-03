# Jupyter + `uv` Workspace Template (Non-Packaged)

Reusable template for Jupyter notebook labs, coursework, and exploratory data/ML projects managed with [`uv`](https://docs.astral.sh/uv/) (`[tool.uv] package = false`) and structural Git merge-conflict guardrails for `.ipynb` files.

---

## Structure

```text
.
├── .gitattributes             # Binds *.ipynb to structural clean, merge, and diff drivers
├── .gitignore                 # Standard Python, uv, Jupyter, data, models, and .env ignores
├── .githooks/
│   └── pre-commit             # Blocks commits with broken JSON or conflict markers in .ipynb
├── scripts/
│   ├── ipynb_git_driver.py    # Stdlib-only structural .ipynb clean/merge/diff/check tool
│   └── setup_git_notebook.sh  # Activates local .git/config drivers and hooks
├── .python-version            # Pinned Python version (3.11)
├── pyproject.toml             # Core notebook dependencies (non-packaged)
└── README.md
```

---

## Quick Start (New Project)

### Option A: Copy from local template
```bash
cp -r ~/templates/jupyter-uv-non-packaged my-new-project
cd my-new-project
git init -b main
uv sync
bash scripts/setup_git_notebook.sh
```

### Option B: Use as a GitHub Template Repository
1. Push this folder to GitHub and enable **Settings → General → Template repository**.
2. Create a new repo from the template, clone it, and run:
   ```bash
   uv sync
   bash scripts/setup_git_notebook.sh
   ```

---

## Daily Workflow

- **Add project-specific libraries:**
  ```bash
  uv add scikit-learn seaborn
  ```
- **Run notebooks in VS Code:** Open any `.ipynb` file and select `.venv/bin/python` as the kernel.
- **Or launch JupyterLab ephemerally with `uv`:**
  ```bash
  uv run --with jupyterlab jupyter lab
  ```
- **Execute a notebook top-to-bottom from CLI:**
  ```bash
  uv run jupyter nbconvert --to notebook --execute --inplace my_notebook.ipynb
  ```

---

## Common `uv` & Environment Scenarios

- **Pin or switch the Python version (works before or after `uv sync`):**
  ```bash
  uv python pin 3.11
  uv sync
  ```
  `uv` updates `.python-version`, downloads Python `3.11` if needed, and rebuilds `.venv`. If you pin a version older than `requires-python` in `pyproject.toml`, lower `requires-python` first. Add `--upgrade` (`uv sync --upgrade`) if you also want `uv.lock` refreshed to the latest compatible versions.

- **Add, pin, remove, or upgrade dependencies:**
  ```bash
  uv add scikit-learn                  # Add latest compatible version
  uv add "pyspark==3.5.1"              # Pin an exact version
  uv add --dev pytest ruff             # Add dev-only tools
  uv remove seaborn                    # Remove a package
  uv sync --upgrade                    # Upgrade all unlocked packages in uv.lock
  ```

- **Run commands or JupyterLab with a `.env` file (e.g., `JAVA_HOME`, API keys):**
  ```bash
  uv run --env-file .env python script.py
  uv run --with jupyterlab --env-file .env jupyter lab
  ```

- **Register a named Jupyter kernel (if VS Code or Jupyter doesn't auto-detect `.venv`):**
  ```bash
  uv run python -m ipykernel install --user --name my-project --display-name "Python (my-project)"
  ```

- **Reset a broken `.venv` cleanly from `uv.lock`:**
  ```bash
  rm -rf .venv && uv sync
  ```

- **Resolve a genuine same-line notebook conflict:**
  If two branches edit the exact same line of the same cell, Git flags a conflict while keeping the `.ipynb` valid JSON. Open the notebook in VS Code/Jupyter, resolve the `<<<<<<< ours` / `>>>>>>> theirs` lines inside that cell, save, and commit (`.githooks/pre-commit` verifies no markers remain).

---

## Built-In `.ipynb` Git Guardrails

Once `bash scripts/setup_git_notebook.sh` has been run in a repo:
1. **`git add` (`filter=ipynb-clean`):** Strips volatile `execution`/Colab/VS Code metadata and timestamped `stderr` noise and normalizes JSON formatting, while **preserving all stdout outputs and plots**.
2. **`git merge` / `git pull --rebase` (`merge=ipynb`):** Merges notebooks cell-by-cell instead of raw JSON lines—re-executions and edits to different cells resolve with `0` conflicts, and true same-line cell conflicts keep the `.ipynb` file valid JSON openable in VS Code/Jupyter.
3. **`git diff` (`diff=ipynb`):** Shows clean `# %% [code]` / `# %% [markdown]` cell diffs rather than base64 image blocks.
4. **`git commit` (`.githooks/pre-commit`):** Blocks committing any `.ipynb` file with invalid JSON or unresolved `<<<<<<<` conflict markers.
