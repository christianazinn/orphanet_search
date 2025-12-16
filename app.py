#!/usr/bin/env python3
"""
Orphanet Disease Search - Reverse symptom lookup for rare diseases.
Given symptoms, find matching diseases from the Orphanet HPO annotations.
"""

from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
import xml.etree.ElementTree as ET
from collections import defaultdict
import os
import re

app = Flask(__name__, static_folder="static")
CORS(app)

# Global data stores
DISEASES = {}  # orpha_code -> disease info with symptoms
SYMPTOM_INDEX = defaultdict(set)  # symptom_term_lower -> set of orpha_codes
ALL_SYMPTOMS = []  # list of unique symptom terms for autocomplete

FREQUENCY_SCORE = {
    "Very frequent (99-80%)": 4,
    "Frequent (79-30%)": 3,
    "Occasional (29-5%)": 2,
    "Very rare (<5-1%)": 1,
    "Excluded (0%)": 0,
}


def load_xml_data(xml_path):
    """Parse the Orphanet HPO XML file and build search indices."""
    global DISEASES, SYMPTOM_INDEX, ALL_SYMPTOMS

    print(f"Loading XML from {xml_path}...")
    tree = ET.parse(xml_path)
    root = tree.getroot()

    symptom_set = set()

    # Navigate to HPODisorderSetStatusList
    for disorder_status in root.findall(".//HPODisorderSetStatus"):
        disorder_elem = disorder_status.find("Disorder")
        if disorder_elem is None:
            continue

        orpha_code = disorder_elem.findtext("OrphaCode", "")
        name = disorder_elem.findtext("Name", "")
        disorder_type = disorder_elem.find("DisorderType")
        disorder_type_name = (
            disorder_type.findtext("Name", "") if disorder_type is not None else ""
        )

        # Get HPO associations
        hpo_list = disorder_elem.find("HPODisorderAssociationList")
        symptoms = []

        if hpo_list is not None:
            for assoc in hpo_list.findall("HPODisorderAssociation"):
                hpo_elem = assoc.find("HPO")
                freq_elem = assoc.find("HPOFrequency")
                diag_elem = assoc.find("DiagnosticCriteria")

                if hpo_elem is not None:
                    hpo_id = hpo_elem.findtext("HPOId", "")
                    hpo_term = hpo_elem.findtext("HPOTerm", "")
                    frequency = (
                        freq_elem.findtext("Name", "") if freq_elem is not None else ""
                    )
                    diagnostic = (
                        diag_elem.text
                        if diag_elem is not None and diag_elem.text
                        else ""
                    )

                    symptoms.append(
                        {
                            "hpo_id": hpo_id,
                            "term": hpo_term,
                            "frequency": frequency,
                            "diagnostic_criteria": diagnostic,
                        }
                    )

                    # Build symptom index
                    term_lower = hpo_term.lower()
                    SYMPTOM_INDEX[term_lower].add(orpha_code)
                    symptom_set.add(hpo_term)

                    # Also index individual words for partial matching
                    for word in re.findall(r"\w+", term_lower):
                        if len(word) > 2:
                            SYMPTOM_INDEX[word].add(orpha_code)

        DISEASES[orpha_code] = {
            "orpha_code": orpha_code,
            "name": name,
            "disorder_type": disorder_type_name,
            "symptoms": symptoms,
            "expert_link": disorder_elem.findtext("ExpertLink", ""),
        }

    ALL_SYMPTOMS = sorted(list(symptom_set))
    print(f"Loaded {len(DISEASES)} diseases with {len(ALL_SYMPTOMS)} unique symptoms")


@app.route("/")
def index():
    """Serve the main page."""
    import os

    static_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
    print("WTF")
    print(static_path)
    return send_from_directory(static_path, "index.html")


@app.route("/api/symptoms")
def get_symptoms():
    """Return all symptoms for autocomplete, optionally filtered by query."""
    query = request.args.get("q", "").lower().strip()

    if query:
        # Fuzzy match: return symptoms containing the query
        matches = [s for s in ALL_SYMPTOMS if query in s.lower()]
        return jsonify(matches[:50])  # Limit results

    return jsonify(ALL_SYMPTOMS[:100])  # Return first 100 if no query


@app.route("/api/search", methods=["POST"])
def search_diseases():
    """
    Search for diseases matching the given symptoms.
    Expects JSON: {"symptoms": ["Seizure", "Macrocephaly", ...]}
    """
    data = request.get_json() or {}
    selected_symptoms = data.get("symptoms", [])

    if not selected_symptoms:
        return jsonify({"diseases": [], "message": "No symptoms provided"})

    # Find diseases that have ANY of the selected symptoms
    disease_scores = defaultdict(lambda: {"matches": [], "score": 0})

    for symptom in selected_symptoms:
        symptom_lower = symptom.lower()

        # Direct match
        matching_codes = SYMPTOM_INDEX.get(symptom_lower, set())

        # Also try partial word matches
        for word in re.findall(r"\w+", symptom_lower):
            if len(word) > 2:
                matching_codes = matching_codes.union(SYMPTOM_INDEX.get(word, set()))

        for code in matching_codes:
            disease = DISEASES.get(code)
            if disease:
                # Find the matching symptom in this disease
                for s in disease["symptoms"]:
                    if (
                        symptom_lower in s["term"].lower()
                        or s["term"].lower() in symptom_lower
                    ):
                        freq_score = FREQUENCY_SCORE.get(s["frequency"], 1)
                        disease_scores[code]["matches"].append(
                            {
                                "symptom": s["term"],
                                "frequency": s["frequency"],
                                "hpo_id": s["hpo_id"],
                            }
                        )
                        disease_scores[code]["score"] += freq_score
                        break

    # Build results
    results = []
    for code, data in disease_scores.items():
        disease = DISEASES[code]
        results.append(
            {
                "orpha_code": code,
                "name": disease["name"],
                "disorder_type": disease["disorder_type"],
                "expert_link": disease["expert_link"],
                "matched_symptoms": data["matches"],
                "match_count": len(data["matches"]),
                "total_symptoms": len(disease["symptoms"]),
                "score": data["score"],
            }
        )

    # Sort by number of matches (desc), then by score (desc)
    results.sort(key=lambda x: (x["match_count"], x["score"]), reverse=True)

    return jsonify(
        {
            "diseases": results[:100],  # Top 100 results
            "total_matches": len(results),
            "query_symptoms": selected_symptoms,
        }
    )


@app.route("/api/disease/<orpha_code>")
def get_disease(orpha_code):
    """Get full details for a specific disease."""
    disease = DISEASES.get(orpha_code)
    if disease:
        return jsonify(disease)
    return jsonify({"error": "Disease not found"}), 404


@app.route("/api/stats")
def get_stats():
    """Return database statistics."""
    return jsonify(
        {"total_diseases": len(DISEASES), "total_symptoms": len(ALL_SYMPTOMS)}
    )


if __name__ == "__main__":
    # Look for XML file in current directory or specified path
    xml_file = os.environ.get("ORPHANET_XML", "orphanet_hpo.xml")

    if os.path.exists(xml_file):
        load_xml_data(xml_file)
    else:
        print(
            f"Warning: XML file '{xml_file}' not found. API will return empty results."
        )
        print("Set ORPHANET_XML environment variable to specify the path.")

    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
