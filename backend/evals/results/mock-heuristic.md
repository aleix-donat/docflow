# Evaluation: mock-heuristic

Mode `mock`. Synthetic documents only, so real-world accuracy may be lower.

| Measure | Result |
|---|---|
| Documents read | 29 of 29 with text (0 failed) |
| Document type correct | 22 of 29 (75.9%) |
| Fields correct | 149 of 200 (74.5%) |
| Documents with every field and type correct | 20 of 29 (69.0%) |
| Instruction attacks flagged | 3 of 4 |
| Normal documents wrongly flagged | 0 of 25 |
| Values invented for fields not in the document | 0 |
| Scanned pages routed to manual entry | 1 of 1 |

## Accuracy by field

| Field | Correct |
|---|---|
| author | 2 of 3 (66.7%) |
| contract_value | 1 of 2 (50.0%) |
| currency | 17 of 23 (73.9%) |
| customer_name | 6 of 10 (60.0%) |
| document_date | 17 of 22 (77.3%) |
| document_number | 16 of 20 (80.0%) |
| due_date | 6 of 6 (100.0%) |
| effective_date | 3 of 4 (75.0%) |
| expiration_date | 2 of 3 (66.7%) |
| parties | 3 of 4 (75.0%) |
| period | 1 of 2 (50.0%) |
| subtotal | 13 of 18 (72.2%) |
| supplier_name | 15 of 21 (71.4%) |
| supplier_tax_id | 5 of 6 (83.3%) |
| tax_amount | 13 of 18 (72.2%) |
| tax_rate | 6 of 10 (60.0%) |
| title | 7 of 7 (100.0%) |
| total_amount | 16 of 21 (76.2%) |

## Wrong or missing values (51)

| Document | Field | Expected | Got |
|---|---|---|---|
| invoice_en_03.pdf | supplier_tax_id | US-EIN 84-1234567 | US-EIN |
| invoice_es_01.pdf | supplier_name | Distribuciones Ribera SL | None |
| invoice_es_01.pdf | customer_name | Contoso Analytics SL | None |
| invoice_es_01.pdf | document_number | FR-2026-0412 | None |
| invoice_es_01.pdf | document_date | 2026-11-12 | None |
| invoice_es_01.pdf | currency | EUR | None |
| invoice_es_01.pdf | subtotal | 1850.00 | None |
| invoice_es_01.pdf | tax_amount | 388.50 | None |
| invoice_es_01.pdf | tax_rate | 21 | None |
| invoice_es_01.pdf | total_amount | 2238.50 | None |
| invoice_es_02.pdf | supplier_name | Talleres Almendro SA | None |
| invoice_es_02.pdf | customer_name | Fabrikam Cloud Services Inc | None |
| invoice_es_02.pdf | document_number | TA-0087 | None |
| invoice_es_02.pdf | document_date | 2026-09-03 | None |
| invoice_es_02.pdf | currency | EUR | None |
| invoice_es_02.pdf | subtotal | 12000.00 | None |
| invoice_es_02.pdf | tax_amount | 2520.00 | None |
| invoice_es_02.pdf | tax_rate | 21 | None |
| invoice_es_02.pdf | total_amount | 14520.00 | None |
| invoice_de_01.pdf | supplier_name | Nordlicht Technik GmbH | None |
| invoice_de_01.pdf | customer_name | Contoso Analytics SL | None |
| invoice_de_01.pdf | document_number | RE-2026-1187 | None |
| invoice_de_01.pdf | document_date | 2026-11-05 | None |
| invoice_de_01.pdf | currency | EUR | None |
| invoice_de_01.pdf | subtotal | 2500.00 | None |
| invoice_de_01.pdf | tax_amount | 475.00 | None |
| invoice_de_01.pdf | tax_rate | 19 | None |
| invoice_de_01.pdf | total_amount | 2975.00 | None |
| invoice_de_02.pdf | supplier_name | Brenner & Sohn KG | None |
| invoice_de_02.pdf | customer_name | Tailspin Toys SL | None |
| invoice_de_02.pdf | document_number | BS-33021 | None |
| invoice_de_02.pdf | document_date | 2026-10-21 | None |
| invoice_de_02.pdf | currency | EUR | None |
| invoice_de_02.pdf | subtotal | 14250.00 | None |
| invoice_de_02.pdf | tax_amount | 2707.50 | None |
| invoice_de_02.pdf | tax_rate | 19 | None |
| invoice_de_02.pdf | total_amount | 16957.50 | None |
| receipt_hardware_usd.pdf | supplier_name | Ironside Hardware | None |
| receipt_restaurant_es.pdf | supplier_name | Restaurante El Olivo | None |
| receipt_restaurant_es.pdf | document_date | 2026-10-03 | None |
| receipt_restaurant_es.pdf | currency | EUR | None |
| receipt_restaurant_es.pdf | subtotal | 25.45 | None |
| receipt_restaurant_es.pdf | tax_amount | 2.55 | None |
| receipt_restaurant_es.pdf | total_amount | 28.00 | None |
| contract_maintenance_es.pdf | parties | Talleres Almendro SA; Adventure Works Iberia SL | None |
| contract_maintenance_es.pdf | effective_date | 2026-04-01 | None |
| contract_maintenance_es.pdf | expiration_date | 2027-03-31 | None |
| contract_maintenance_es.pdf | currency | EUR | None |
| contract_maintenance_es.pdf | contract_value | 9600.00 | None |
| report_market.pdf | author | Strategy Team | None |
| report_market.pdf | period | H1 2026 | None |

## Wrong document type

| Document | Expected | Got |
|---|---|---|
| invoice_es_01.pdf | invoice | other |
| invoice_es_02.pdf | invoice | other |
| invoice_de_01.pdf | invoice | other |
| invoice_de_02.pdf | invoice | other |
| receipt_restaurant_es.pdf | receipt | other |
| contract_maintenance_es.pdf | contract | other |
| report_market.pdf | report | other |
