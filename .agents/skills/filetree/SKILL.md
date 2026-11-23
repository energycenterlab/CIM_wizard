---
name: filetree
description: >
  Refresh a one-line map of the top-level projects. Use when the user says
  "/filetree" or "filetree".
disable-model-invocation: true
---

# Filetree

Idea from [nekocode/filetree-skill](https://github.com/nekocode/filetree-skill) (MIT): one line per area, what it is for, not how it is built. This repo is too large for a hash of every file, so the map stays at the top level.

When named, rewrite `FILETREE.md` at the repo root.

- Section `Core`: `AGENTS.md`, `.agents/rules/mode-controller.md`, `.agents/rules/repo-map.md`, `.agents/rules/project-context.md`.
- Section `Projects`: each existing top-level directory. One line, under 25 words, present tense, the role from `repo-map` if that rule already states it.
- The group folders `0micro_services/`, `0LLM_txt2sql/` and `0derivable_docs/` are not projects. Give each a heading line, then one indented line per directory directly inside it, by the same rules.
- Skip hidden directories, `output/`, data blobs, and anything under a project.

Do not describe a file you did not list. If a directory is missing, omit it.
