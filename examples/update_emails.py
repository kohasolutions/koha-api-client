"""Correct patrons' email addresses from a CSV file with the columns cardnumber,email.

python examples/update_emails.py emails.csv           shows what would change
python examples/update_emails.py emails.csv --write   changes it
"""

import csv
import sys

from koha_api import Koha

# Koha wants these with every change to a patron. The fields left out keep their value.
REQUIRED = ("surname", "library_id", "category_id")

write = "--write" in sys.argv
koha = Koha.from_config()
with open(sys.argv[1], newline="", encoding="utf-8-sig") as file:
    for line in csv.DictReader(file):
        patron = next(koha.patrons.search(cardnumber=line["cardnumber"], limit=1), None)
        if patron is None:
            print(f"{line['cardnumber']}: no such patron")
        elif patron["email"] != line["email"]:
            print(f"{line['cardnumber']}: {patron['email']} -> {line['email']}")
            if write:
                body = {name: patron[name] for name in REQUIRED}
                koha.put(f"/patrons/{patron['patron_id']}", {**body, "email": line["email"]})
if not write:
    print("Nothing was changed. Add --write to change it.")
