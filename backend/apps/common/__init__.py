"""Shared primitives: base models, money/hashrate fields, enums, middleware.

Nothing in `apps.common` may import from another app. Every other app depends
on this one, so a cycle here breaks the whole project.
"""
