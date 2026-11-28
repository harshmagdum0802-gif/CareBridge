---
title: Readmission Risk Model User Guide
category: operations
tags: [risk model, risk score, risk drivers, risk tier, clinician review, explainability, limitations, worklist]
source: CareBridge General Hospital internal guide (synthetic, written for this demo; describes how this application's model output should be read, not an official guideline)
updated: 2026-10-01
---
# Readmission Risk Model User Guide

## What the score means
The risk score is the model's estimate of the probability that a patient will have an unplanned readmission within 30 days of discharge. A score of 30 means that, among similar patients in the historical data, about 30 in 100 were readmitted within 30 days. It is an estimate for a group of similar patients, not a prediction about one person, and it does not replace clinical judgement.

## Where the model comes from and its limits
The model was trained on a public, de-identified dataset of hospital encounters of patients with diabetes in the United States between 1999 and 2008. Users should keep these limits in mind.

- The data are old and come from one country; practice and medicines have changed.
- All patients in the data had diabetes, so the model is less reliable for other populations.
- The model has no vital signs, laboratory values beyond HbA1c and glucose categories, functional status or social information.
- Its ability to separate patients who will be readmitted from those who will not is modest, which is typical for readmission models.
- Calendar dates in this demonstration are synthetic.

The model card screen shows the measured performance on held-out data, including calibration and results by patient group.

## Risk tiers
Patients are placed in four tiers using cut-offs fixed when the model was trained: critical (top 5 percent of scores), high (next 15 percent), moderate (next 30 percent) and low (bottom half). Tiers decide how intensive the suggested transitional care is and whether clinician review is mandatory. High and critical flags and their plans must be reviewed by a clinician.

## Reading the risk drivers
Each patient has a list of drivers: the features that pushed the score up or down compared with an average patient, with their relative size. Drivers explain the model's arithmetic. They are associations in historical data and are not proof of cause.

- Fixed drivers, such as prior admissions, age or the primary diagnosis, cannot be changed, but they show who needs closer follow-up.
- Modifiable drivers, such as the number of medicines, a medication change, glucose control or the discharge destination, point to actions the team can take.

A driver that lowers the score is not a reason to withhold care that the clinician judges necessary.

## How drivers map to interventions
The assistant links suggested interventions to drivers and to screening flags. Examples: frequent prior admissions or emergency visits suggest a follow-up call series; many medicines or a medication change suggest pharmacist reconciliation; an insulin change suggests an insulin teach-back session; a high HbA1c suggests diabetes education; a long stay in an older adult suggests a fall-risk assessment and home support. Social flags such as living alone or a transport barrier are not model inputs and are handled by rules.

## Clinician review and override
The clinician can confirm a risk flag, override the tier with a reason, or dismiss the flag. An override changes the effective tier used by the worklist. Every decision is recorded in the audit trail with the reviewer's name and time. Suggested plans are drafts until approved, modified or rejected.

## What-if exploration
The what-if tool shows how the score would change if an input changed, for example a different discharge destination. It describes the model, not the patient: changing a recorded value does not by itself change the patient's real risk.

## Good practice
Use the score to prioritise attention, not to deny care. Combine it with what the team knows and the patient says. Report surprising scores so that the model can be reviewed.
