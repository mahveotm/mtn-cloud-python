# Budgets, environments, scaling and wiki pages

`cloud.budgets`, `cloud.environments`, `cloud.scale_thresholds` and
`cloud.wiki_pages` support `list()`, `iter_all()`, `get(id)`,
`get_by_name(name)`, `create()`, `update(id, ...)` and `delete(id)`.
Deletion reports acceptance.

## Review a budget

```python
budget = cloud.budgets.get_by_name("operations")
print(budget.scope, budget.currency, budget.interval, budget.costs)
```

Use `budgets.create(name, costs=[...], interval="year")` to record a
reporting budget in the account currency. Supply one yearly, four
quarterly or twelve monthly amounts with `interval` set to `year`,
`quarter` or `month`. Update the interval and costs together. The
default scope is `account`. Supply `scope_id` for a `cloud`, `group`
or `user` budget. A budget does not enforce a spending limit.

## Deployment settings

`environments.create(name, code="dev")` creates an active private
environment. Use `description`, `visibility` and `active` to customize it.

```python
rule = cloud.scale_thresholds.create(
    "web-cpu",
    min_count=2,
    max_count=5,
    scale_increment=1,
    cpu_enabled=True,
    min_cpu=25,
    max_cpu=80,
)
```

`auto_up` and `auto_down` default to false. CPU, disk and memory
thresholds use percentages. For disk and memory, use `disk_enabled`,
`min_disk`, `max_disk`, `memory_enabled`, `min_memory` and `max_memory`.
Review capacity and cost before enabling automatic scaling.

## Wiki pages

`wiki_pages.create(name, category="operations", content=markdown)`
publishes a page. Omit `content` to start with a blank page.
MTN strips one trailing newline. Replacing `content`
on update sends the whole Markdown document.
