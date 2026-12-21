<?xml version="1.0" encoding="UTF-8"?>
<!--
  Synthesizer ADE 1.1 example: one city model (Torino) with two syntheses, TS_1 and TS_2.
  - Energy Center building B1000: TS_1 takes its height from OSM, TS_2 from the municipality
    (heights are illustrative), and each synthesis gives it the LoD1 solid of its height (1.1).
  - TS_1 assumes 3.0 m per storey, TS_2 branches from TS_1 and assumes 3.3 m.
  - Both reuse the 12 m fallback-height method.
  - Building b_6552 carries the estimates of both alternatives.
  - lamp_est_w123456_3 is a lamp pole that is not in the official data: TS_1 generated it.
  Validate: ../README.md, section "Validate".
-->
<core:CityModel xmlns:core="http://www.opengis.net/citygml/2.0"
                xmlns:bldg="http://www.opengis.net/citygml/building/2.0"
                xmlns:frn="http://www.opengis.net/citygml/cityfurniture/2.0"
                xmlns:gen="http://www.opengis.net/citygml/generics/2.0"
                xmlns:gml="http://www.opengis.net/gml"
                xmlns:xlink="http://www.w3.org/1999/xlink"
                xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
                xmlns:syn="http://www.polito.it/cim/ade/synthesizer/1.0"
                xsi:schemaLocation="http://www.opengis.net/citygml/building/2.0 http://schemas.opengis.net/citygml/building/2.0/building.xsd
                                    http://www.opengis.net/citygml/cityfurniture/2.0 http://schemas.opengis.net/citygml/cityfurniture/2.0/cityFurniture.xsd
                                    http://www.opengis.net/citygml/generics/2.0 http://schemas.opengis.net/citygml/generics/2.0/generics.xsd
                                    http://www.polito.it/cim/ade/synthesizer/1.0 ../schema/synthesizer-ade-1.0.xsd">
  <gml:name>Torino</gml:name>

  <!-- ===== the methods (features, reusable) ===== -->
  <gml:featureMember>
    <syn:SynthesisMethod gml:id="method_height_osm">
      <gml:name>Building height from OpenStreetMap</gml:name>
      <syn:methodType codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/MethodType.xml">sourceSelection</syn:methodType>
      <syn:formula>measuredHeight = OSM height tag, or building:levels * 3 m</syn:formula>
      <syn:targetProperty>bldg:measuredHeight</syn:targetProperty>
      <syn:inputDataset>https://www.openstreetmap.org/</syn:inputDataset>
    </syn:SynthesisMethod>
  </gml:featureMember>

  <gml:featureMember>
    <syn:SynthesisMethod gml:id="method_height_municipality">
      <gml:description>Building heights of the Comune di Torino municipal data.</gml:description>
      <gml:name>Building height from the municipality</gml:name>
      <syn:methodType codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/MethodType.xml">sourceSelection</syn:methodType>
      <syn:formula>measuredHeight = municipal height attribute</syn:formula>
      <syn:targetProperty>bldg:measuredHeight</syn:targetProperty>
    </syn:SynthesisMethod>
  </gml:featureMember>
  <gml:featureMember>
    <syn:SynthesisMethod gml:id="method_fallback_height">
      <gml:description>Buildings without a LiDAR or cadastral height get a fixed height.</gml:description>
      <gml:name>Fallback building height</gml:name>
      <syn:methodType codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/MethodType.xml">defaultValue</syn:methodType>
      <syn:formula>measuredHeight = fallbackHeight</syn:formula>
      <syn:assumption>A typical Torino residential building has about 4 storeys.</syn:assumption>
      <syn:targetProperty>bldg:measuredHeight</syn:targetProperty>
      <syn:parameter>
        <syn:MethodParameter><syn:name>fallbackHeight</syn:name><syn:value>12</syn:value><syn:uom>m</syn:uom></syn:MethodParameter>
      </syn:parameter>
      <syn:softwareName>cim_wizard env_info_modeler</syn:softwareName>
    </syn:SynthesisMethod>
  </gml:featureMember>

  <gml:featureMember>
    <syn:SynthesisMethod gml:id="method_lod1_extrusion">
      <gml:name>LoD1 solid: footprint extruded by the height</gml:name>
      <syn:methodType codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/MethodType.xml">rule</syn:methodType>
      <syn:formula>lod1Solid = footprint at ground height, extruded by measuredHeight</syn:formula>
      <syn:targetProperty>bldg:lod1Solid</syn:targetProperty>
      <syn:softwareName>cis core_logic add_building_boxes</syn:softwareName>
    </syn:SynthesisMethod>
  </gml:featureMember>

  <gml:featureMember>
    <syn:SynthesisMethod gml:id="method_storeys_30">
      <gml:name>Storeys from height, 3.0 m per storey</gml:name>
      <syn:methodType codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/MethodType.xml">rule</syn:methodType>
      <syn:formula>storeysAboveGround = max(1, round(measuredHeight / storeyHeight))</syn:formula>
      <syn:assumption>All storeys have the same height.</syn:assumption>
      <syn:assumption>The roof storey is not counted.</syn:assumption>
      <syn:targetProperty>bldg:storeysAboveGround</syn:targetProperty>
      <syn:parameter>
        <syn:MethodParameter><syn:name>storeyHeight</syn:name><syn:value>3.0</syn:value><syn:uom>m</syn:uom></syn:MethodParameter>
      </syn:parameter>
    </syn:SynthesisMethod>
  </gml:featureMember>

  <gml:featureMember>
    <syn:SynthesisMethod gml:id="method_storeys_33">
      <gml:name>Storeys from height, 3.3 m per storey</gml:name>
      <syn:methodType codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/MethodType.xml">rule</syn:methodType>
      <syn:formula>storeysAboveGround = max(1, round(measuredHeight / storeyHeight))</syn:formula>
      <syn:assumption>Pre-1945 buildings in the centre have higher storeys.</syn:assumption>
      <syn:targetProperty>bldg:storeysAboveGround</syn:targetProperty>
      <syn:parameter>
        <syn:MethodParameter><syn:name>storeyHeight</syn:name><syn:value>3.3</syn:value><syn:uom>m</syn:uom></syn:MethodParameter>
      </syn:parameter>
    </syn:SynthesisMethod>
  </gml:featureMember>

  <gml:featureMember>
    <syn:SynthesisMethod gml:id="method_lamps_spacing">
      <gml:name>Street lamps every 25 m</gml:name>
      <syn:methodType codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/MethodType.xml">proceduralGeneration</syn:methodType>
      <syn:formula>place a lamp every spacing metres along each OSM street centreline, alternating sides</syn:formula>
      <syn:assumption>Streets without OSM lamps are lit like streets with them.</syn:assumption>
      <syn:parameter>
        <syn:MethodParameter><syn:name>spacing</syn:name><syn:value>25</syn:value><syn:uom>m</syn:uom></syn:MethodParameter>
      </syn:parameter>
      <syn:inputDataset>https://www.openstreetmap.org/</syn:inputDataset>
    </syn:SynthesisMethod>
  </gml:featureMember>

  <!-- ===== the alternatives (city objects) ===== -->
  <core:cityObjectMember>
    <syn:Synthesis gml:id="TS_1">
      <gml:name>TS_1 baseline estimates</gml:name>
      <core:creationDate>2026-12-15</core:creationDate>
      <syn:status codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/SynthesisStatus.xml">active</syn:status>
      <syn:purpose>Fill missing heights, storeys and street lamps for the energy model.</syn:purpose>
      <syn:baseModel>torino_dt_v2.5</syn:baseModel>
      <syn:creator>CIM Wizard team</syn:creator>
      <syn:randomSeed>42</syn:randomSeed>
      <syn:step><syn:SynthesisStep><syn:stepNumber>0</syn:stepNumber><syn:method xlink:href="#method_height_osm"/></syn:SynthesisStep></syn:step>
      <syn:step><syn:SynthesisStep><syn:stepNumber>1</syn:stepNumber><syn:method xlink:href="#method_fallback_height"/></syn:SynthesisStep></syn:step>
      <syn:step><syn:SynthesisStep><syn:stepNumber>2</syn:stepNumber><syn:method xlink:href="#method_storeys_30"/></syn:SynthesisStep></syn:step>
      <syn:step><syn:SynthesisStep><syn:stepNumber>3</syn:stepNumber><syn:method xlink:href="#method_lamps_spacing"/></syn:SynthesisStep></syn:step>
    </syn:Synthesis>
  </core:cityObjectMember>

  <core:cityObjectMember>
    <syn:Synthesis gml:id="TS_2">
      <gml:name>TS_2 high storeys</gml:name>
      <core:creationDate>2026-12-15</core:creationDate>
      <syn:status codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/SynthesisStatus.xml">draft</syn:status>
      <syn:baseModel>torino_dt_v2.5</syn:baseModel>
      <syn:parentSynthesis xlink:href="#TS_1"/>
      <syn:step><syn:SynthesisStep><syn:stepNumber>0</syn:stepNumber><syn:method xlink:href="#method_height_municipality"/></syn:SynthesisStep></syn:step>
      <syn:step><syn:SynthesisStep><syn:stepNumber>1</syn:stepNumber><syn:method xlink:href="#method_fallback_height"/></syn:SynthesisStep></syn:step>
      <syn:step>
        <syn:SynthesisStep>
          <syn:stepNumber>2</syn:stepNumber>
          <syn:method xlink:href="#method_storeys_33"/>
          <syn:note>Replaces TS_1 step 2.</syn:note>
        </syn:SynthesisStep>
      </syn:step>
    </syn:Synthesis>
  </core:cityObjectMember>

  <!-- ===== same object, same city model, a different height per synthesis ===== -->
  <core:cityObjectMember>
    <bldg:Building gml:id="B1000">
      <gml:name>Energy Center</gml:name>
      <syn:attributeEstimate>
        <syn:AttributeEstimate>
          <syn:targetProperty>bldg:measuredHeight</syn:targetProperty>
          <syn:numericValue uom="m">18.5</syn:numericValue>
          <syn:dataOrigin codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/DataOrigin.xml">volunteered</syn:dataOrigin>
          <syn:confidence>0.6</syn:confidence>
          <syn:method xlink:href="#method_height_osm"/>
          <syn:synthesis xlink:href="#TS_1"/>
        </syn:AttributeEstimate>
      </syn:attributeEstimate>
      <syn:attributeEstimate>
        <syn:AttributeEstimate>
          <syn:targetProperty>bldg:measuredHeight</syn:targetProperty>
          <syn:numericValue uom="m">21.0</syn:numericValue>
          <syn:dataOrigin codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/DataOrigin.xml">official</syn:dataOrigin>
          <syn:confidence>0.9</syn:confidence>
          <syn:method xlink:href="#method_height_municipality"/>
          <syn:synthesis xlink:href="#TS_2"/>
        </syn:AttributeEstimate>
      </syn:attributeEstimate>
      <!-- 1.1: the LoD1 solid each synthesis's height gives (a 20 m x 20 m footprint, illustrative) -->
      <syn:geometryEstimate>
        <syn:GeometryEstimate>
          <syn:targetProperty>bldg:lod1Solid</syn:targetProperty>
          <syn:lod>1</syn:lod>
          <syn:geometry>
                  <gml:Solid gml:id="B1000_lod1_TS_1" srsName="EPSG:32632" srsDimension="3"><gml:exterior><gml:CompositeSurface>
                    <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">394200 4.9913e+06 239 394200 4.99132e+06 239 394220 4.99132e+06 239 394220 4.9913e+06 239 394200 4.9913e+06 239</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>
                    <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">394200 4.9913e+06 257.5 394220 4.9913e+06 257.5 394220 4.99132e+06 257.5 394200 4.99132e+06 257.5 394200 4.9913e+06 257.5</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>
                    <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">394200 4.9913e+06 239 394220 4.9913e+06 239 394220 4.9913e+06 257.5 394200 4.9913e+06 257.5 394200 4.9913e+06 239</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>
                    <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">394220 4.9913e+06 239 394220 4.99132e+06 239 394220 4.99132e+06 257.5 394220 4.9913e+06 257.5 394220 4.9913e+06 239</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>
                    <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">394220 4.99132e+06 239 394200 4.99132e+06 239 394200 4.99132e+06 257.5 394220 4.99132e+06 257.5 394220 4.99132e+06 239</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>
                    <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">394200 4.99132e+06 239 394200 4.9913e+06 239 394200 4.9913e+06 257.5 394200 4.99132e+06 257.5 394200 4.99132e+06 239</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>
                  </gml:CompositeSurface></gml:exterior></gml:Solid>
          </syn:geometry>
          <syn:dataOrigin codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/DataOrigin.xml">derived</syn:dataOrigin>
          <syn:method xlink:href="#method_lod1_extrusion"/>
          <syn:synthesis xlink:href="#TS_1"/>
          <syn:input>bldg:measuredHeight (method_height_osm)</syn:input>
        </syn:GeometryEstimate>
      </syn:geometryEstimate>
      <syn:geometryEstimate>
        <syn:GeometryEstimate>
          <syn:targetProperty>bldg:lod1Solid</syn:targetProperty>
          <syn:lod>1</syn:lod>
          <syn:geometry>
                  <gml:Solid gml:id="B1000_lod1_TS_2" srsName="EPSG:32632" srsDimension="3"><gml:exterior><gml:CompositeSurface>
                    <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">394200 4.9913e+06 239 394200 4.99132e+06 239 394220 4.99132e+06 239 394220 4.9913e+06 239 394200 4.9913e+06 239</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>
                    <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">394200 4.9913e+06 260 394220 4.9913e+06 260 394220 4.99132e+06 260 394200 4.99132e+06 260 394200 4.9913e+06 260</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>
                    <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">394200 4.9913e+06 239 394220 4.9913e+06 239 394220 4.9913e+06 260 394200 4.9913e+06 260 394200 4.9913e+06 239</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>
                    <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">394220 4.9913e+06 239 394220 4.99132e+06 239 394220 4.99132e+06 260 394220 4.9913e+06 260 394220 4.9913e+06 239</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>
                    <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">394220 4.99132e+06 239 394200 4.99132e+06 239 394200 4.99132e+06 260 394220 4.99132e+06 260 394220 4.99132e+06 239</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>
                    <gml:surfaceMember><gml:Polygon><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">394200 4.99132e+06 239 394200 4.9913e+06 239 394200 4.9913e+06 260 394200 4.99132e+06 260 394200 4.99132e+06 239</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>
                  </gml:CompositeSurface></gml:exterior></gml:Solid>
          </syn:geometry>
          <syn:dataOrigin codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/DataOrigin.xml">derived</syn:dataOrigin>
          <syn:method xlink:href="#method_lod1_extrusion"/>
          <syn:synthesis xlink:href="#TS_2"/>
          <syn:input>bldg:measuredHeight (method_height_municipality)</syn:input>
        </syn:GeometryEstimate>
      </syn:geometryEstimate>
    </bldg:Building>
  </core:cityObjectMember>

  <!-- ===== an official building with estimated attributes ===== -->
  <core:cityObjectMember>
    <bldg:Building gml:id="b_6552">
      <syn:origin>
        <syn:ObjectOrigin>
          <syn:dataOrigin codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/DataOrigin.xml">official</syn:dataOrigin>
          <syn:source>Torino municipal footprints (env_info_modeler CSV)</syn:source>
        </syn:ObjectOrigin>
      </syn:origin>
      <syn:attributeEstimate>
        <syn:AttributeEstimate>
          <syn:targetProperty>bldg:measuredHeight</syn:targetProperty>
          <syn:numericValue uom="m">12</syn:numericValue>
          <syn:dataOrigin codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/DataOrigin.xml">assumed</syn:dataOrigin>
          <syn:confidence>0.2</syn:confidence>
          <syn:uncertainty uom="m">6</syn:uncertainty>
          <syn:method xlink:href="#method_fallback_height"/>
          <syn:synthesis xlink:href="#TS_1"/>
        </syn:AttributeEstimate>
      </syn:attributeEstimate>
      <syn:attributeEstimate>
        <syn:AttributeEstimate>
          <syn:targetProperty>bldg:storeysAboveGround</syn:targetProperty>
          <syn:numericValue uom="count">4</syn:numericValue>
          <syn:dataOrigin codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/DataOrigin.xml">estimated</syn:dataOrigin>
          <syn:confidence>0.5</syn:confidence>
          <syn:method xlink:href="#method_storeys_30"/>
          <syn:synthesis xlink:href="#TS_1"/>
          <syn:input>bldg:measuredHeight</syn:input>
        </syn:AttributeEstimate>
      </syn:attributeEstimate>
      <syn:attributeEstimate>
        <syn:AttributeEstimate>
          <syn:targetProperty>bldg:storeysAboveGround</syn:targetProperty>
          <syn:numericValue uom="count">4</syn:numericValue>
          <syn:dataOrigin codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/DataOrigin.xml">estimated</syn:dataOrigin>
          <syn:confidence>0.4</syn:confidence>
          <syn:method xlink:href="#method_storeys_33"/>
          <syn:synthesis xlink:href="#TS_2"/>
          <syn:input>bldg:measuredHeight</syn:input>
        </syn:AttributeEstimate>
      </syn:attributeEstimate>
      <!-- the value the CityGML property itself carries = the estimate of the active synthesis (TS_1) -->
      <bldg:measuredHeight uom="m">12</bldg:measuredHeight>
      <bldg:storeysAboveGround>4</bldg:storeysAboveGround>
    </bldg:Building>
  </core:cityObjectMember>

  <!-- ===== an object that exists only in TS_1 ===== -->
  <core:cityObjectMember>
    <frn:CityFurniture gml:id="lamp_est_w123456_3">
      <syn:origin>
        <syn:ObjectOrigin>
          <syn:dataOrigin codeSpace="http://www.polito.it/cim/ade/synthesizer/1.0/codelists/DataOrigin.xml">synthetic</syn:dataOrigin>
          <syn:confidence>0.3</syn:confidence>
          <syn:generatedBy xlink:href="#method_lamps_spacing"/>
          <syn:generatedIn xlink:href="#TS_1"/>
        </syn:ObjectOrigin>
      </syn:origin>
      <frn:class>street lighting</frn:class>
      <frn:function>street lamp</frn:function>
    </frn:CityFurniture>
  </core:cityObjectMember>
</core:CityModel>
