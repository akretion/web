"""Données de démo pour resource_timeline.

A lancer dans un odoo shell :
    odoo shell -d db_construction --no-http < seed.py

- duplique et planifie des ordres de fabrication (charge des postes)
- crée un bureau d'études : 3 personnes, des tâches qui se chevauchent
  (surcharge), des dépendances et une absence
"""

from datetime import date, datetime, time, timedelta

from odoo.fields import Command as cmd

TZ = "Europe/Paris"


def workday(offset):
    """Jour ouvré à `offset` jours ouvrés d'aujourd'hui."""
    day = date.today()
    while day.weekday() >= 5:
        day += timedelta(days=1)
    while offset:
        day += timedelta(days=1)
        if day.weekday() < 5:
            offset -= 1
    return day


def utc(day, hour):
    # heure de Paris en hiver = UTC + 1
    return datetime.combine(day, time(hour - 1))


env.user.tz = TZ

# --- Fabrication : plus d'OF pour charger les postes de travail ---
mos = env["mrp.production"]
for mo in mos.search([("name", "in", ["WH/MO/DEMO1", "WH/MO/DEMO2"])]):
    for _i in range(3):
        mo.copy()
mos.search([("state", "=", "draft")]).action_confirm()
mos.search([("state", "=", "confirmed"), ("workorder_ids", "!=", False)]).button_plan()

# --- Bureau d'études : personnes ---
people = {}
for login, name in [
    ("alice", "Alice Martin"),
    ("bruno", "Bruno Petit"),
    ("chloe", "Chloé Durand"),
]:
    user = env["res.users"].search([("login", "=", login)])
    if not user:
        user = env["res.users"].create(
            {
                "name": name,
                "login": login,
                "password": login,
                "tz": TZ,
                "group_ids": [cmd.link(env.ref("project.group_project_user").id)],
            }
        )
    if "hr.employee" in env:
        employee = env["hr.employee"].search([("user_id", "=", user.id)])
        employee = employee or env["hr.employee"].create(
            {"name": name, "user_id": user.id}
        )
        resource = employee.resource_id
    else:
        resource = env["resource.resource"].search([("user_id", "=", user.id)])
        resource = resource or env["resource.resource"].create(
            {"name": name, "user_id": user.id}
        )
    people[login] = (user, resource)

# --- Bureau d'études : tâches ---
project = env["project.project"].search([("name", "=", "Bureau d'études")])
project = project or env["project.project"].create({"name": "Bureau d'études"})
project.task_ids.unlink()


def task(name, login, first, last, hours, deps=None):
    return env["project.task"].create(
        {
            "name": name,
            "project_id": project.id,
            "user_ids": [cmd.link(people[login][0].id)],
            "planned_date_begin": utc(workday(first), 8),
            "date_deadline": utc(workday(last), 17),
            "allocated_hours": hours,
            "depend_on_ids": [cmd.link(d.id) for d in deps or []],
        }
    )


cuisine = task("Étude cuisine Martinez", "alice", 0, 4, 24)
padel = task("Plans club de padel", "alice", 2, 6, 30)
task("Note de calcul charpente", "alice", 7, 9, 16, [padel])
releves = task("Relevés sur site", "bruno", 0, 1, 12)
plans = task("Plans d'exécution", "bruno", 2, 8, 40, [releves])
task("Nomenclature fabrication", "bruno", 9, 10, 10, [plans])
task("Dossier DOE", "chloe", 1, 5, 20, [cuisine])
task("Chiffrage variante", "chloe", 4, 6, 18)

# --- Absence de Bruno : 2 jours ---
bruno = people["bruno"][1]
env["resource.calendar.leaves"].create(
    {
        "name": "Congés Bruno",
        "resource_id": bruno.id,
        "calendar_id": bruno.calendar_id.id,
        "date_from": utc(workday(4), 1),
        "date_to": utc(workday(5), 23),
    }
)

env.cr.commit()
print("seed ok")
