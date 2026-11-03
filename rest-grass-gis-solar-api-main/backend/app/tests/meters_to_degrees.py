import math

def meters_to_degrees(distance_m: float, latitude_deg: float) -> float:
    """
    Convert distance from meters to degrees for a geographic CRS
    (for example, EPSG:4326).

    Parameters
    ----------
    distance_m : float
        Distance in meters (for example, 0.5 for half a meter).
    latitude_deg : float
        Mean latitude of the area (for example, 45 for northern Italy).

    Returns
    -------
    float : Equivalent distance in degrees.
    """
    if distance_m <= 0:
        return 0.0

    # Length of one degree in the latitude direction
    deg_lat = distance_m / 111195.0

    # Length of one degree in the longitude direction (depends on cos(lat))
    deg_lon = distance_m / (111195.0 * math.cos(math.radians(latitude_deg)))

    # Average value used for v.buffer
    deg_avg = (deg_lat + deg_lon) / 2.0

    return deg_avg
