# Torino digital shadow: the film's narrative (v4)

About 3 min 25 s in five chapters, plus a short stop at the riverside to compare the model with a photo. Each
chapter opens with a title slide. The slides and the on-screen captions use the text below. The voice-over is
written to be read at a calm pace, about 2.5 words a second, so each part fits the footage under it.

The tone is for a general audience: what the model is and what it can do, not how the software works. The few
technical names (CityGML, Energy ADE, 3DCityDB, Dynamizer, EnergyPlus) appear once each and are explained in the
same sentence.

---

## Opening (0:00–0:04)

**Title card:** Torino Digital Shadow · *A city model that keeps time*

**Voice-over:**
> This is Torino as a digital shadow: a model of the city that you can explore and that changes with time.

**Slide:** *Shadow or twin?* · A digital shadow of Torino · *The difference is the direction in which the data flows.*

| | On the slide |
|---|---|
| Digital shadow · city → model | Data flows one way: the model follows the real city, like the live positions of trams and buses. This is what the film shows. |
| Digital twin · city ⇄ model | Data flows both ways: the model also acts on the city, for example by steering heating or traffic lights. A possible next step. |

**Voice-over:**
> We call it a digital shadow, not a twin: data flows from the city into the model, like the live positions of
> trams. A twin would also act back on the city.

---

## 1 · The data: one model of the city (0:04–0:26)

**Slide:** *One model of the city*

| Step | On the slide |
|---|---|
| CityGML 2.0 + Energy ADE | The open standard for 3D cities: every object has a shape and a meaning. The Energy ADE adds what energy studies need: rooms, schedules, weather. |
| 3DCityDB | One open database for the whole city: 52,003 buildings, 104,969 street trees, 51,090 street lamps, roads, relief, water, the transport network. |
| 3D tiles | The city is cut into tiles, at several levels of detail. |
| Web browser | Only the tiles in view are downloaded, as the camera moves. Nothing to install. |

**Footage:** a bird's view over the centre, then Piazza Castello and the Mole.

**Captions:**
- *Torino in one model* · Buildings, roads, trees, street lamps and landmarks in one open database
- *Piazza Castello and the Mole* · Streamed to the browser tile by tile: only what the camera sees is downloaded

**Voice-over:**
> Every building, street, tree and lamp is an object that knows what it is and where it is. We describe them with
> CityGML, the open standard for 3D cities, and its Energy extension, which adds rooms, schedules and weather.
> All of it lives in one open database, 3DCityDB. To reach a browser, the city is cut into tiles, and only the
> tiles you are looking at travel over the network.

---

## 2 · Time: Dynamizers in Parco del Valentino (0:26–0:47)

**Slide:** *A model that changes with time*

| Step | On the slide |
|---|---|
| A city object | A tree, a room, a street lamp. |
| A Dynamizer | Says which of its properties changes, and from when to when. |
| A time series | The values over time: measured, simulated or scheduled. |
| The viewer's clock | Moves the whole scene to any moment. |

Note on the slide: in Parco del Valentino, 104,969 street trees in 36 colour groups by species, one Dynamizer each.

**Footage:** an orbit of Parco del Valentino and its castle while a whole year passes.

**Caption:**
- *A year in Parco del Valentino* · Each tree's crown follows its Dynamizer: summer green, autumn colours, bare winter, spring

**Voice-over:**
> A city is never still. A Dynamizer links one property of an object, like the colour of a tree, to values over
> time. The model itself does not change: the viewer's clock picks the right value for the moment you are looking
> at. Here, a whole year passes in Parco del Valentino in twelve seconds.

---

## 3 · Energy: from an EnergyPlus model to the city model (0:47–1:08)

**Slide:** *From an EnergyPlus model to the city model*

| Step | On the slide |
|---|---|
| EnergyPlus model | The Energy Center's simulation model: its IDF file and its geometry, 41 thermal zones. |
| Placed in the city | Turned and moved until its outline fits the building's footprint in the database. |
| Thermal zones in CityGML | Each zone becomes an Energy ADE thermal zone of the building, in 3DCityDB. |
| Results over time | The simulated temperatures and loads, every 15 minutes of the year, linked by Dynamizers. |

Note on the slide: it works the other way too: the database prepares EnergyPlus inputs for any building in Torino.

**Footage:** across the city to the Energy Center, orbiting it while a July day runs from 07:00 to 20:00.

**Caption:**
- *The Energy Center on a July day* · 41 zones coloured by the air temperature EnergyPlus simulated for them

**Voice-over:**
> The Energy Center's energy model was built for EnergyPlus, the building simulation program. We bring it into
> the city model: its 41 zones are fitted onto the building's footprint and stored as thermal zones, next
> to every other building in Torino. The simulation results come along as time series, so the
> zones change colour as a summer day goes by.

---

## Interlude: the model next to a photo (1:08–1:43)

No slide: the camera flies on from the Energy Center, across the Po.

**Captions:**
- *Across the Po to the hill* · The trees move on to late November
- *Sunlight on the hill, 30 November* · The sun follows the clock, from dawn to noon, with shadows
- *Down to eye level by the Po* · 1.7 m above the riverside path, facing the hill

Then the photo slides in over the model, and the two stand side by side.

**Voice-over:**
> How close is the shadow to the real city? We fly across the Po to the hill, with the sun moving as the clock runs
> from dawn to noon, and come down to the riverside path, where a phone photo was taken. Same place, same
> direction, same lens: river, bridge and hill line up. What the shadow leaves out is just as clear: the woods,
> the bridge's arches, the clouds.

---

## 4 · Movement: trams and buses (1:43–2:15)

**Slide:** *Moving objects*

| Step | On the slide |
|---|---|
| GTT's live feed | Every tram and bus reports its GPS position every 10 seconds. |
| citydb_gateway | Our web service puts each position onto its route in the model. |
| The viewer | Moves each vehicle smoothly between two positions. |
| 3D models | A tram or a bus of the right length, its line number on top. |

Note on the slide: metro line M1 is driverless and sends no positions: its trains will follow the timetable.

**Footage:** the whole network over the centre at 10× speed; then trams 13 and 15 and several bus lines on Via Po,
near the Mole, at 2× speed. Recorded at the evening rush on Tuesday 1 December 2026.

**Captions:**
- *Trams and buses at the evening rush* · Every GTT vehicle in service, at 10× speed
- *Via Po, by the Mole* · Each tram and bus moves between two GPS positions along its route, at 2× speed

**Voice-over:**
> Buildings stand still; trams and buses do not. The public transport network, with its lines, stops and tracks,
> is part of the city model. The vehicles are not added as new objects: only their position changes. Every ten
> seconds, GTT reports where each tram and bus is. Our gateway puts each position onto its
> route, and the viewer moves a 3D tram or bus smoothly from one position to the next.

---

## 5 · Night: lamps, windows and Christmas lights (2:15–2:41)

**Slide:** *Torino at night*

| Item | On the slide |
|---|---|
| 51,090 street lamps | On from dusk to dawn. 833 are mapped; the rest are estimated along lit roads. |
| 1.4 million windows | Lit by the typical schedules of homes, offices and schools. |
| Luci d'Artista: *Noi* | 15 red arches by Luigi Stoisa in Via Garibaldi, up from 20 November to 10 February. |

Note on the slide: the same clock drives them all. Torino's weather file says when daylight fades.

**Footage:** dusk over the centre on Monday 14 December. At 16:00 the street lamps and the windows switch on, the
sky darkens, and the camera goes down into Via Garibaldi, under the red arches, to eye level.

**Captions:**
- *Dusk, Monday 14 December* · At 16:00 the street lamps and the windows switch on
- *Into Via Garibaldi* · *Noi*, by Luigi Stoisa: 15 red arches, lit from dusk to dawn

**Voice-over:**
> The same clock runs the night. When Torino's weather file says the daylight is fading, more than fifty thousand
> street lamps switch on. Windows light up following the daily routines of homes and offices. And in Via
> Garibaldi, Noi, the Christmas light work by Luigi Stoisa, glows red over the street, as it does every winter.

---

## Closing (2:41–2:46)

**End card:** Torino Digital Shadow · CityGML 2.0 · Energy ADE · 3DCityDB · 3D Tiles · Dynamizer

Credits: GTT S.p.A. (GTFS and GTFS-Realtime, non-commercial use); OpenStreetMap contributors; Torino-Caselle weather
file (climate.onebuilding.org, TMYx); EUReCA lighting schedules; Cesium.

**Voice-over:**
> One open model of the city, from the database to your browser, and from the past to the moment you choose.
