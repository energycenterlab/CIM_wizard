import geopandas as gpd
import pandas as pd


def summarize_building_addresses(
    addresses: gpd.GeoDataFrame,
    buildings: gpd.GeoDataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Count addresses per building and group buildings by confidence mix."""
    matched = addresses.loc[addresses["building_id"].notna()].copy()
    matched["confidence_label"] = matched["assignment_confidence"].map(lambda value: f"{float(value):.1f}")

    address_counts = matched.groupby("building_id").size()
    confidence_mix = matched.groupby("building_id")["confidence_label"].agg(
        lambda labels: " + ".join(sorted(set(labels)))
    )

    per_building = pd.DataFrame({"building_id": buildings["building_id"]})
    per_building["address_count"] = per_building["building_id"].map(address_counts).fillna(0).astype(int)
    per_building["confidence_mix"] = per_building["building_id"].map(confidence_mix)

    count_labels = [str(count) for count in range(11)] + ["more than 10"]
    address_count_table = (
        per_building["address_count"]
        .map(lambda count: "more than 10" if count > 10 else str(int(count)))
        .value_counts()
        .reindex(count_labels, fill_value=0)
        .rename_axis("addresses_per_building")
        .rename("buildings")
        .to_frame()
    )

    with_addresses = per_building[per_building["address_count"] > 0].copy()
    is_mixed = with_addresses["confidence_mix"].str.contains("+", regex=False)
    same_confidence_table = (
        with_addresses.loc[~is_mixed, "confidence_mix"]
        .value_counts()
        .sort_index()
        .rename_axis("confidence")
        .rename("buildings")
        .to_frame()
    )
    mixed_confidence_table = (
        with_addresses.loc[is_mixed, "confidence_mix"]
        .value_counts()
        .rename_axis("confidence_mix")
        .rename("buildings")
        .to_frame()
    )
    return address_count_table, same_confidence_table, mixed_confidence_table
