"""Project-state schedules and contract default text."""
STATE_TERMS = {
'NY': """NEW YORK — STATE-SPECIFIC TERMS & CONDITIONS

1. Right to Cancel. The Customer may cancel this Agreement by providing written notice to PRO LEGACY CORP before midnight of the third business day following the date of signing, without penalty or obligation, as provided by New York General Business Law §771. Any legally permitted emergency exception must be documented in accordance with applicable law.

2. Deposits and Payments. All advance payments shall be handled in accordance with New York Lien Law §71-a, including applicable escrow or alternative security requirements. Any refunds resulting from a lawful cancellation shall be processed within the period required by applicable law.

3. Changes and Additional Work. Any changes to the agreed scope, materials, price, or project schedule must be documented and approved in writing by both Parties.

4. Legal Compliance. This Agreement is subject to New York State and applicable local home improvement laws. The Contractor shall provide all legally required consumer notices, insurance disclosures, and mechanic's lien information.

5. Consumer Protection. Nothing in this Agreement shall limit or waive any nonwaivable rights or remedies available to the Customer under New York law.""",
'NJ': """NEW JERSEY — STATE-SPECIFIC TERMS & CONDITIONS

1. Right to Cancel. The Customer may cancel this Agreement for any reason before midnight of the third business day after receiving a copy of the signed Agreement, without penalty.

2. Cancellation Procedure. To cancel, the Customer must provide a signed and dated written notice by registered or certified mail, return receipt requested, or by personal delivery to:

PRO LEGACY CORP
1 New King St, Ste 107
West Harrison, NY 10604
Phone: (845) 504-7219

3. Refund Policy. If the Customer exercises the statutory right to cancel within the permitted period, all payments received shall be refunded within thirty (30) days after the Contractor receives the cancellation notice.

4. Contract Modifications. All changes to the scope of work, materials, pricing, or other contractual terms shall be documented in writing and signed by the Parties as required by New Jersey law.

5. Legal Compliance. The Contractor shall comply with applicable New Jersey home improvement laws, including contractor registration, required insurance disclosures, and written warranty obligations. Nothing in this Agreement shall waive the Customer's statutory rights.""",
'CT': """CONNECTICUT — STATE-SPECIFIC TERMS & CONDITIONS

1. Right to Cancel. The Customer may cancel this Agreement without penalty before midnight of the third business day following the date of signing, in accordance with Connecticut law. Saturdays are considered business days for purposes of this cancellation period, except when an applicable legal holiday occurs.

2. Notice of Cancellation. PRO LEGACY CORP shall provide the Customer with the legally required Notice of Cancellation in duplicate, indicating the exact cancellation deadline. The notice shall be incorporated into the Agreement as required by law.

3. Refund Policy. In the event of a timely and valid statutory cancellation, the Contractor shall return payments received within ten (10) business days after receiving the cancellation notice, as required by applicable law.

4. Emergency Services. Where permitted by law, the Customer may request immediate emergency services through a separate, properly executed written waiver satisfying Connecticut's legal requirements.

5. Legal Compliance. This Agreement shall include the Contractor's valid Connecticut Home Improvement Contractor registration number, required project dates, signatures, and all mandatory consumer disclosures. Any contractual modifications must be made in writing.

6. Consumer Rights. Nothing in this Agreement shall restrict or waive any nonwaivable protections provided under Connecticut law.""",
}

DEFAULT_INSTRUCTIONS = "Before work begins, the Owner shall remove or securely protect vehicles, outdoor furniture, plants, fragile items, valuables, and other property that may be affected by the work area. The Owner shall also keep children and pets away from active work zones and identify any known concealed hazards."
DEFAULT_PAYMENT = "The Customer agrees to make payment according to the amounts, deadlines, and written schedule agreed by the Parties. Any work outside the agreed scope requires written approval through a Change Order. Specific payment milestones, methods, and special conditions for this project:"
DEFAULT_FINANCING = "When financing is selected, the Owner agrees to comply with the payment amounts, due dates, and terms established with the financing provider. Financing does not limit or waive any nonwaivable consumer rights under this contract."
CARD_NOTICE = "No additional card processing surcharge is added. The contract total is the agreed project price; card payments are processed securely through Stripe."
DEFAULT_WORKMANSHIP = "PRO LEGACY CORP warrants the workmanship performed within the expressly agreed project scope, for the duration and under the conditions specified in the project-specific warranty schedule or signed addendum. A claim must identify the contract, property and alleged defect, and the Contractor must have a reasonable opportunity to inspect and remedy a verified covered workmanship defect. This provision does not state a warranty period unless that period is expressly recorded in writing; nonwaivable legal rights remain unaffected."
DEFAULT_MANUFACTURER_WARRANTY = "Any applicable manufacturer warranty is provided by the product manufacturer, separately from PRO LEGACY CORP’s workmanship warranty, and depends on the installed product, eligibility, registration and written warranty documents. Only the manufacturer warranty actually issued for the specified materials applies; no particular duration, enhanced plan or coverage is promised unless expressly identified in this Agreement and the applicable manufacturer documentation."
DEFAULT_REPAIR_WARRANTY = "For repair-only or localized corrective work, warranty coverage applies solely to the expressly identified repaired area and workmanship, for the duration recorded in the project-specific warranty schedule or signed addendum. It does not extend to unrelated or unrepaired portions of the property. A separate duration must be stated in writing before any particular term is represented to the Customer."
