import pandas as pd
import meraki
import requests
from bs4 import BeautifulSoup
import config
import sys
import pathlib
from PyQt5 import QtCore, QtWidgets, QtWebEngineWidgets

# Load your API key from config.py
api_key = config.api_key

# ============================================================
# STEP 1: Get the EOL Table from the Cisco Meraki Documentation
# ============================================================

url = 'https://documentation.meraki.com/General_Administration/Other_Topics/Meraki_End-of-Life_(EOL)_Products_and_Dates'
response = requests.get(url)
soup = BeautifulSoup(response.text, 'html.parser')

# Find all tables on the page and pick the one that includes 'Product' or 'Model'
tables = soup.find_all('table')
eol_df = None
target_table = None
for t in tables:
    if 'Product' in t.text or 'Model' in t.text:
        eol_df = pd.read_html(str(t))[0]
        target_table = t
        break

if eol_df is None:
    raise Exception("❌ Could not find an EOL product table on the Meraki page.")

# Extract upgrade links from table
links = []
for row in target_table.find_all('tr'):
    row_links = []
    for a in row.find_all('a', href=True):
        row_links.append(f"<a href='{a['href']}' target='_blank'>{a.text}</a>")
    links.append(', '.join(row_links) if row_links else '')

# Pad links list if needed
while len(links) < len(eol_df):
    links.append('')

eol_df['Upgrade Path'] = links[:len(eol_df)]
eol_df.rename(columns=lambda c: c.strip(), inplace=True)

print(f"✅ Loaded EOL table with {len(eol_df)} rows and columns: {list(eol_df.columns)}")

# ============================================================
# STEP 2: Fetch Organization and Inventory Information
# ============================================================

dashboard = meraki.DashboardAPI(api_key)
orgs = dashboard.organizations.getOrganizations()
print("\nYour API Key has access to the following organizations:")
for i, org in enumerate(orgs, start=1):
    print(f"{i} - {org['name']}")

choice = input("\nType the number of the org or orgs (separated by commas) that you wish to obtain lifecycle information for: ")
int_choice = [int(x.strip()) - 1 for x in choice.split(',')]
org_list = [orgs[i] for i in int_choice]

# Create inventory list for each org
inventory_list = [
    {f"{org['name']} - {org['id']}": dashboard.organizations.getOrganizationInventoryDevices(org['id'], total_pages='all')}
    for org in org_list
]

# ============================================================
# STEP 3: Generate EOL Reports (with normalized model matching)
# ============================================================

eol_report_list = []

for inventory in inventory_list:
    for key, inv_data in inventory.items():
        inventory_df = pd.DataFrame(inv_data)

        # Consider only assigned (in-use) devices
        inventory_df_assigned = inventory_df.loc[~inventory_df['networkId'].isna()].copy()
        if inventory_df_assigned.empty:
            print(f"No assigned devices found for {key}")
            continue

        # Normalize the model strings from inventory
        inventory_df_assigned['model_norm'] = (
            inventory_df_assigned['model']
            .astype(str)
            .str.upper()
            .str.replace('-HW', '', regex=False)
            .str.replace(' ', '', regex=False)
        )

        # Normalize the Product column from EOL data
        eol_df['Product_norm'] = (
            eol_df['Product']
            .astype(str)
            .str.upper()
            .str.replace(' ', '', regex=False)
            .str.replace('\xa0', '', regex=False)
        )

        # Count models
        model_counts = inventory_df_assigned['model_norm'].value_counts()

        # Map by fuzzy/partial match
        total_units = []
        for product in eol_df['Product_norm']:
            matched = [cnt for mdl, cnt in model_counts.items() if product in mdl or mdl in product]
            total_units.append(sum(matched) if matched else 0)

        eol_df['Total Units'] = total_units
        eol_report = eol_df[eol_df['Total Units'] > 0].sort_values(by="Total Units", ascending=False)

        if eol_report.empty:
            print(f"No EOL matches found for organization: {key}")
            continue

        eol_report.reset_index(drop=True, inplace=True)
        eol_report_list.append({"name": key, "report": eol_report})


# ============================================================
# STEP 4: Generate HTML Report
# ============================================================

page_title_text = 'Cisco Meraki Lifecycle Report'
title_text = 'Cisco Meraki Lifecycle Report'
intro_text = '''
This report lists all of your equipment currently in use that has an End-of-Life announcement.
They are ordered by the Total Units column, and the Upgrade Path column links to the EoS announcement
with recommended upgrade paths.
'''

html = f"""
<html>
    <head>
        <meta charset='UTF-8'>
        <title>{page_title_text}</title>
        <style>
            body {{ font-family: Arial, sans-serif; margin: 20px; }}
            table {{ border-collapse: collapse; margin-top: 20px; width: 95%; }}
            th {{ background-color: #04AA6D; color: white; padding: 8px; text-align: left; }}
            td {{ padding: 8px; }}
            tr:nth-child(even) {{ background-color: #f2f2f2; }}
            h1, h2 {{ color: #333; }}
        </style>
    </head>
    <body>
        <img src='cisco-meraki-logo.png' width="400"><br>
        <h1>{title_text}</h1>
        <p>{intro_text}</p>
"""

for report in eol_report_list:
    html += f"""
        <h2>{report['name']}</h2>
        {report['report'].to_html(render_links=True, escape=False, index=False)}
    """

html += """
    </body>
</html>
"""

with open('html_report.html', 'w', encoding='utf-8') as f:
    f.write(html)

print("✅ HTML report created: html_report.html")

# ============================================================
# STEP 5: Export to PDF using QtWebEngine
# ============================================================

def html_to_pdf(html_path, pdf_path):
    app = QtWidgets.QApplication(sys.argv)
    page = QtWebEngineWidgets.QWebEnginePage()

    def on_pdf_finished(filename, status):
        print(f"✅ PDF export finished: {filename} (status={status})")
        QtWidgets.QApplication.quit()

    def on_load_finished(status):
        if status:
            page.printToPdf(pdf_path)
        else:
            print("❌ Failed to load HTML for PDF export")
            QtWidgets.QApplication.quit()

    page.pdfPrintingFinished.connect(on_pdf_finished)
    page.loadFinished.connect(on_load_finished)
    page.load(QtCore.QUrl.fromLocalFile(html_path))
    app.exec_()

CURRENT_DIR = str(pathlib.Path().absolute())
html_path = f"{CURRENT_DIR}/html_report.html"
pdf_path = f"{CURRENT_DIR}/Lifecycle Report.pdf"

html_to_pdf(html_path, pdf_path)
