import pandas as pd

from ._sampling import deterministic_uniform, weighted_pick

HEATING_SCOPE = {
    "Central heating system for several dwellings": "Centralized",
    "Centralized": "Centralized",
    "Individual heating system for a single dwelling": "Single",
    "Single heating devices for dwelling as a whole": "Single",
    "Autonomous": "Single",
}
PART_OF_DWELLING = "Single heating devices for part of dwelling"
CARRIER_FUEL = {
    "Natural gas": "Natural Gas",
    "Natural Gas": "Natural Gas",
    "Gas oil": "Oil",
    "Fuel oil": "Oil",
    "Electricity": "Electric",
    "District heating": "DH",
}


def _xml_bool(value: object) -> str | None:
    if value is True or str(value).lower() == "true":
        return "true"
    if value is False or str(value).lower() == "false":
        return "false"
    return None


def _writable(device: pd.Series) -> bool:
    element = device["device_element"]
    if element == "Boiler":
        return _xml_bool(device["has_condensation"]) is not None
    if element == "HeatPump":
        return isinstance(device["heat_source"], str) and device["heat_source"] != ""
    return isinstance(element, str) and element != ""


def _narrow(candidates: pd.DataFrame, fuel: str, cluster: object) -> pd.DataFrame:
    if fuel == "Natural Gas" and cluster == "Condensing boiler":
        narrowed = candidates[candidates["machine"].str.startswith("Condensing")]
    elif fuel == "Natural Gas" and cluster == "Standard boiler":
        narrowed = candidates[candidates["machine"].str.startswith("Traditional")]
    elif fuel == "Electric" and cluster == "Heat pump":
        machine = candidates["machine"].fillna("")
        narrowed = candidates[machine.str.contains("Heat Pump") | machine.str.contains("HP Staffel")]
    else:
        return candidates
    return candidates if narrowed.empty else narrowed


def assign_heating_devices(
    buildings: pd.DataFrame,
    energy_systems: pd.DataFrame,
    random_seed: int = 42,
) -> pd.DataFrame:
    """One ready EuReCa heating device per building, or a reason when none is written."""
    ready = energy_systems.loc[
        energy_systems["record_kind"].eq("eureca_ready")
        & energy_systems["service"].eq("spaceHeating")
    ].copy()
    ready = ready.loc[ready.apply(_writable, axis=1)]
    grouped = {
        key: rows for key, rows in ready.groupby(["eureca_fuel", "plant_scope"], dropna=False)
    }

    names, codespaces, elements, condensations, heat_sources, methods = [], [], [], [], [], []
    for building_id, heating, carrier, cluster in zip(
        buildings["building_id"],
        buildings["heating_system_type"],
        buildings["energy_carrier"],
        buildings["cluster_heat_generator"],
    ):
        if heating == PART_OF_DWELLING:
            names.append(None)
            codespaces.append(None)
            elements.append(None)
            condensations.append(None)
            heat_sources.append(None)
            methods.append("heats part of a dwelling; EuReCa names are Centralized or Single")
            continue
        scope = HEATING_SCOPE.get(heating)
        fuel = CARRIER_FUEL.get(carrier)
        candidates = grouped.get((fuel, scope))
        if scope is None or fuel is None or candidates is None or candidates.empty:
            names.append(None)
            codespaces.append(None)
            elements.append(None)
            condensations.append(None)
            heat_sources.append(None)
            methods.append("no schema-complete ready name for this carrier and heating type")
            continue
        pool = _narrow(candidates, fuel, cluster)
        chosen = weighted_pick(
            pool.to_dict("records"),
            [1.0] * len(pool),
            deterministic_uniform(random_seed, building_id, "eureca_name"),
        )
        names.append(chosen["eureca_name"])
        codespaces.append(chosen["eureca_codespace"])
        elements.append(chosen["device_element"])
        condensations.append(_xml_bool(chosen["has_condensation"]))
        heat_sources.append(chosen["heat_source"] if isinstance(chosen["heat_source"], str) else None)
        methods.append("ready EuReCa name for this carrier, scope and cluster")

    return pd.DataFrame({
        "building_id": buildings["building_id"].to_numpy(),
        "eureca_name": names,
        "eureca_codespace": codespaces,
        "device_element": elements,
        "has_condensation": condensations,
        "heat_source": heat_sources,
        "heating_device_method": methods,
    })
