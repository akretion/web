"""Vérifie resource_timeline côté serveur (odoo shell, sans commit)."""

from datetime import datetime, timedelta

tl = env["resource.timeline"]
recs = tl.search([])
print("items", len(recs), "wo", len(recs.filtered(lambda r: r.kind == "wo")))
for r in recs.filtered("resource_id").sorted("resource_id")[:40]:
    print(f"  {r.resource_id.name:15} {r.kind:4} {r.date_start} {r.date_stop} {r.hours:5.1f} deps={r.dep_ids.ids} {r.name}")

# fond : semaine courante + suivante
start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
res_ids = recs.resource_id.ids
bg = tl.get_background(res_ids, start, start + timedelta(days=14))
for res_id, vals in bg.items():
    name = env["resource.resource"].browse(res_id).name
    cells = " ".join(f"{c['start'][5:10]}:{c['percent']}%" for c in vals["load"])
    print(f"{name:15} off={len(vals['off'])} {cells}")

# déplacement d'un OT : +1 jour, et changement de poste
wo = recs.filtered(lambda r: r.kind == "wo")[:1]
other = env["mrp.workcenter"].search([("resource_id", "!=", wo.resource_id.id)], limit=1)
print("WO before", wo.res_id, wo.date_start, wo.date_stop, wo.resource_id.name)
wo.write({
    "date_start": wo.date_start + timedelta(days=1),
    "date_stop": wo.date_stop + timedelta(days=1),
    "resource_id": other.resource_id.id,
})
origin = env["mrp.workorder"].browse(wo.res_id)
print("WO after ", origin.date_start, origin.date_finished, origin.workcenter_id.name)

# tâche : déplacement sur une autre personne
task = recs.filtered(lambda r: r.kind == "task" and r.resource_id)[:1]
bruno = env["resource.resource"].search([("user_id.login", "=", "bruno")], limit=1)
task.write({"resource_id": bruno.id, "date_start": task.date_start, "date_stop": task.date_stop})
print("task users", env["project.task"].browse(task.res_id).user_ids.mapped("name"))

# interdit : OT sur une personne
try:
    wo.write({"resource_id": bruno.id})
except Exception as e:
    print("refused:", e)
# temps prévu : OT (la fin suit la durée) et tâche
wo = tl.browse(wo.id)
print("WO hours before", wo.hours, wo.date_start, wo.date_stop)
wo.write({"hours": wo.hours + 2})
wo = tl.browse(wo.id)
print("WO hours after ", wo.hours, wo.date_start, wo.date_stop)
task.write({"hours": 50})
print("task allocated", env["project.task"].browse(task.res_id).allocated_hours)
env.cr.rollback()
