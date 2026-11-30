"""Stand-in for the DB: buildings in 3 chunks, an empty features table with a primary key."""
import sqlite3, random
random.seed(0)
con = sqlite3.connect("db.sqlite")
con.executescript("""
drop table if exists buildings; drop table if exists stage; drop table if exists features;
create table buildings (id integer primary key, chunk text, area real, dsm real, dtm real);
create table stage (chunk text, step text, building_id integer, value real, primary key (chunk, step, building_id));
create table features (building_id integer, feature text, value real, primary key (building_id, feature));
""")
rows = [(i, f"c{1 + i % 3}", random.uniform(50, 900), random.uniform(250, 290), random.uniform(235, 245)) for i in range(3000)]
con.executemany("insert into buildings values (?,?,?,?,?)", rows)
con.commit()
