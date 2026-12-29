"""DCM • hall_seed000_d000 | rev 2 coordination model | IFC4

    python output/solution.py [destination.ifc]

Issued drawings A-101/301/601/602, M-101, E-101 and F-101, revision 2
(2026-07-27). No external data or templates. Set-out is in mm from SW / FFL.
The only metre inputs are translations passed to edit_object_placement.

Scope and interpretation:
* Three distribution paths, not a fabrication model. CHW is ONE connected
  service route with a twin section per M-101: each path segment sweeps two
  distinct jacketed DN100 solids. Common Axis measures route metres; physical
  pipe metres are twice that, with supply and return at separate elevations.
  No hydraulic short between them. DN50 takeoffs, drops and fittings are not
  separate runs. Coverage and reach are in plan.
* Full coordination envelopes, including the M-101 jacket. Axis lines meet
  at junctions. Swept bodies butt at the face of the through run, i.e. the
  junction volume is charged to one solid only. Busway on slab stanchions.
* A-301 note 6: model the access panel, not a solid plenum. No speculative
  walls or structural slabs: top of slab and soffit are bounding datums.
* Exchange note: no project IFC typing table, local-front convention or
  Pset_DCM data dictionary accompanies the seven sheets. The explicit IFC4
  mapping below, local +Y front and named property sets are the coordination
  interpretation, subject to confirmation against the recipient's template.
"""
from collections import defaultdict
from math import ceil, sqrt
from pathlib import Path
import sys
import uuid

import ifcopenshell as ifc
from ifcopenshell.api.geometry import edit_object_placement
import ifcopenshell.validate
import numpy as np


HALL = 'hall_seed000_d000'
L, W, H = 27000, 21000, 3600
GRID, PANEL, SLAB = 600, 35, -900
DEFLECTOR = H - 25.4
# M-101 entry, notes 3-4. One twin main at the common plan station.
# Vertical order: supply, return, tray. Equalise residual gaps in the
# 514.6 mm band between headroom and ceiling deflector keep-clear zone.
JACKET = 168.3
SUPPLY_Z, RETURN_Z = 2697., 2878.
CHW_Z = (SUPPLY_Z+RETURN_Z)/2
PAIR_DEPTH = RETURN_Z-SUPPLY_Z+JACKET
ENTRY = 9900
ROOF_T = 55.5
CAB_H, CAB_D = 2000, 1200
ROOF_W, DOOR_T = 1400, 60

# A-601: C = C1, N = N1, U = in-row CU, S = spare, - = structural skip.
# Preserve every unoccupied pitch. Each CA ends at the common east jamb.
#      CL Y  front    from 1800       from 11400      row end
ROWS = {
    'A': (3000,  'SOUTH', 'CCCCUCCCNCCCU', 'CCCCCCSUCCCCC',  19200),
    'B': (6000,  'NORTH', 'CCCCUCCCCCNNU', 'CCCCCCCSUCCCCC', 19800),
    'C': (8400,  'SOUTH', 'CCCUCCCCCC--U', 'NCCCCUSC--CCC',  19400),
    'D': (11400, 'NORTH', 'CCCCUCCCNNCCU', 'CCCCCCCSUCCCCC', 19800),
    'E': (13800, 'SOUTH', 'CCCCUCCCCCNCU', 'CCCCCCSUCCCCC',  19200),
    'F': (16800, 'NORTH', 'CCCCUCCCCC--U', 'NNCCCCCS-UCCCC', 20200),
}
# A-101 detail 2 and A-602: two 8400-long kits per cold aisle. W/E
# doors outside the panels, flush to ends. F-101 heads 500 in from ends.
KITS = (('BC', 7200), ('DE', 12600))
PANELS = ((1800, 10200), (11400, 19800))
# F-101 note 3 and dimensioned detail 2 govern over symbol offsets on
# the reduced plan (A-101 note 1: do not scale). SP-C-51 and SP-C-54
# plot close to the column edges, INSIDE the 1500 square keep-out.
# Preserve the shown directions (west / south) and move one 600 tile
# to the nearest clear tile centre. Confirm these two set-outs on issue.
RELOCATED = {(16500, 16500): (15900, 16500),
             (25500, 16500): (25500, 15900)}

# ObjectType : (IFC class, PredefinedType, RGB, transparency)
TYPES = {
    'Rack': ('IfcFurniture', 'USERDEFINED', '47596E', 0),
    'Column': ('IfcColumn', 'COLUMN', '919BA5', 0),
    'RaisedFloor': ('IfcSlab', 'FLOOR', 'DBE0E5', 0.18),
    'CRAH': ('IfcUnitaryEquipment', 'AIRHANDLER', '218575', 0),
    'PDU': ('IfcElectricDistributionBoard', 'DISTRIBUTIONBOARD', 'EF963D', 0),
    'ContainmentRoof': ('IfcPlate', 'USERDEFINED', '9B84D2', 0.54),
    'ContainmentDoor': ('IfcDoor', 'DOOR', '745CA6', 0.41),
    'Sprinkler': ('IfcFireSuppressionTerminal', 'SPRINKLER', 'D22428', 0),
    'CableTray': ('IfcCableCarrierSegment', 'CABLETRAYSEGMENT', '275CC5', 0),
    'Busway': ('IfcCableSegment', 'BUSBARSEGMENT', 'E04C20', 0),
    'CHW': ('IfcPipeSegment', 'RIGIDSEGMENT', '009FB1', 0),
    'BuswaySupport': ('IfcBuildingElementProxy', 'USERDEFINED', '7C848E', 0),
}
# Mark, ObjectType, distribution system, outer section, tier, low/high
# header ordinates. Shared headers are in the overlap of the two 2500 mm
# service strips. The central header serves C/D straight from the entry.
# CT and BW cannot stack in 514.6 clear with 300 separation (need 574).
PATHS = (
    ('CT-1', 'CableTray', 'DATA',         683,   127,   3038, 5100, 14700),
    ('BW-1', 'Busway',    'ELECTRICAL',   128,   147,   -300, 5250, 14550),
    ('CHW-1','CHW',       'CHILLEDWATER', JACKET, PAIR_DEPTH, CHW_Z, 4500, 15300),
)


def tile(x, y):
    """A-101 note 3: letter(s) and two-digit number of SW footprint tile."""
    i = int(x // GRID) + 1
    col = ''
    while i:
        i, letter = divmod(i - 1, 26)
        col = chr(65 + letter) + col
    return f'{col}{int(y // GRID) + 1:02d}'


def guid(text):
    return ifc.guid.compress(uuid.uuid5(uuid.NAMESPACE_URL, HALL + '/' + text).hex)


class Hall:
    def __init__(self):
        self.file = ifc.file(schema='IFC4')
        self.new = self.file.create_entity
        self.file.header.file_name.name = HALL + '.ifc'
        self.file.header.file_name.time_stamp = '2026-07-27T00:00:00'
        self.file.header.file_name.author = ('MEP Coordination',)
        self.file.header.file_name.organization = ('Data Hall',)
        self.file.header.file_name.originating_system = 'DCM | solution.py'
        self.products = []
        self.styles = {}
        self.members = defaultdict(list)
        self.lengths = defaultdict(float)
        self.point2 = self.point(0, 0)
        self.profile_origin = self.new('IfcAxis2Placement2D', self.point2)
        self.origin = self.pose(0, 0, 0)
        self.zdir = self.direction(0, 0, 1)
        self.structure()

    def root(self, cls, key, **kw):
        return self.new(cls, GlobalId=guid(cls + '/' + key), **kw)

    def point(self, *p):
        return self.new('IfcCartesianPoint', tuple(map(float, p)))

    def direction(self, *d):
        return self.new('IfcDirection', tuple(map(float, d)))

    def pose(self, x, y, z, axis=None, ref=None):
        return self.new('IfcAxis2Placement3D', self.point(x, y, z), axis, ref)

    def structure(self):
        units = [self.new('IfcSIUnit', UnitType=k, Prefix=p, Name=n) for k,p,n in (
            ('LENGTHUNIT', 'MILLI', 'METRE'), ('AREAUNIT', None, 'SQUARE_METRE'),
            ('VOLUMEUNIT', None, 'CUBIC_METRE'), ('PLANEANGLEUNIT', None, 'RADIAN'))]
        context = self.new('IfcGeometricRepresentationContext', ContextType='Model',
                           CoordinateSpaceDimension=3, Precision=1.e-5,
                           WorldCoordinateSystem=self.origin, TrueNorth=self.direction(0, 1))
        def sub(name, view):
            return self.new('IfcGeometricRepresentationSubContext', ContextIdentifier=name,
                            ContextType='Model', ParentContext=context, TargetView=view)
        self.body = sub('Body', 'MODEL_VIEW')
        self.axis = sub('Axis', 'GRAPH_VIEW')
        parent = self.root('IfcProject', HALL, Name=HALL, Phase='Coordination / Rev 2',
                           UnitsInContext=self.new('IfcUnitAssignment', units),
                           RepresentationContexts=[context])
        placement = None
        for cls, name in [('IfcSite', 'DC Site'), ('IfcBuilding', 'Data Centre'),
                          ('IfcBuildingStorey', 'Data Hall')]:
            placement = self.new('IfcLocalPlacement', placement, self.origin)
            node = self.root(cls, name, Name=name, ObjectPlacement=placement,
                             CompositionType='ELEMENT')
            self.root('IfcRelAggregates', name, RelatingObject=parent, RelatedObjects=[node])
            parent = node
        self.storey = parent
        parent.Elevation = 0.
        self.pset(parent, 'Hall', HallId=HALL, Length_mm=L, Width_mm=W, ClearHeight_mm=H,
                  TileSize_mm=GRID, StructuralSlabTop_mm=SLAB, FloorPanelThickness_mm=PANEL,
                  ServiceEntryX_mm=0, ServiceEntryY_mm=ENTRY, MinimumHeadroom_mm=2600,
                  DeflectorZ_mm=DEFLECTOR, SprinklerClearance_mm=460, FrontAxis='+Y')

    def pset(self, obj, name, **values):
        kv = []
        for k,v in values.items():
            if v is None:
                continue
            if k.endswith('_mm'):
                data = self.new('IfcLengthMeasure', float(v))
            else:
                t = {bool:'IfcBoolean', int:'IfcInteger', float:'IfcReal', str:'IfcLabel'}
                data = self.new(t[type(v)], v)
            kv.append(self.new('IfcPropertySingleValue', Name=k, NominalValue=data))
        name = 'Pset_DCM_' + name
        key = obj.Name + '/' + name
        group = self.root('IfcPropertySet', key, Name=name, HasProperties=kv)
        self.root('IfcRelDefinesByProperties', key, RelatedObjects=[obj],
                  RelatingPropertyDefinition=group)

    def shade(self, solid, kind, accent):
        _, _, rgb, transparency = TYPES[kind]
        rgb = accent or rgb
        if rgb not in self.styles:
            colour = self.new('IfcColourRgb', None, *(x/255 for x in bytes.fromhex(rgb)))
            shading = self.new('IfcSurfaceStyleShading', colour, float(transparency))
            self.styles[rgb] = self.new('IfcSurfaceStyle', kind, 'BOTH', [shading])
        self.new('IfcStyledItem', Item=solid, Styles=[self.styles[rgb]])

    def product(self, kind, name, xyz, size, *, facing='NORTH', axis=None,
                circular=False, accent=None, **extras):
        """Centred envelope, local +Y = front. Route local X is its run.
        The longitudinal axis of a circular pipe is the solid's extrusion
        direction, not the object placement Z. Section dimensions are mm.
        """
        dx, dy, dz = map(float, size)
        assert min(dx, dy, dz) > 0
        cls, enum, _, _ = TYPES[kind]
        if kind == 'CHW':
            # A single connected pathway with two physically distinct
            # longitudinal solids. In the profile the second coordinate
            # is world Z relative to the common pathway centreline.
            def tube(label, centre):
                r = dy/2
                q = r / sqrt(2.)
                ring = ((r,0.), (q,q), (0.,r), (-q,q), (-r,0.),
                        (-q,-q), (0.,-r), (q,-q))
                # True arcs in quarters keep the cardinal tee contact
                # points even after tessellation for interference tests.
                pts = self.new('IfcCartesianPointList2D',
                               [(u,v+centre-CHW_Z) for u,v in ring])
                arcs = [self.new('IfcArcIndex', indices) for indices in
                        ((1,2,3), (3,4,5), (5,6,7), (7,8,1))]
                outline = self.new('IfcIndexedPolyCurve', pts, arcs, False)
                return self.new('IfcArbitraryClosedProfileDef', 'AREA', label, outline)
            profile = self.new('IfcCompositeProfileDef', 'AREA', 'CHW twin DN100',
                               [tube('CHWS',SUPPLY_Z), tube('CHWR',RETURN_Z)], 'CHWS+CHWR')
        elif circular:
            profile = self.new('IfcCircleProfileDef', 'AREA', None, self.profile_origin, dy/2)
        else:
            profile = self.new('IfcRectangleProfileDef', 'AREA', None, self.profile_origin, dx, dy)
        if kind == 'CHW':
            assert circular and dy == JACKET and dz == PAIR_DEPTH
            position = self.pose(-dx/2, 0, 0, self.direction(1,0,0), self.direction(0,1,0))
            depth = dx
        else:
            position = self.pose(0, 0, -dz/2)
            depth = dz
        solid = self.new('IfcExtrudedAreaSolid', profile, position, self.zdir, depth)
        self.shade(solid, kind, accent)
        shapes = [self.new('IfcShapeRepresentation', self.body, 'Body', 'SweptSolid', [solid])]
        if axis is not None:
            # Relative stationing of the complete centreline, incl. junction.
            line = self.new('IfcPolyline', [self.point(st, 0) for st in axis])
            shapes.append(self.new('IfcShapeRepresentation', self.axis, 'Axis', 'Curve2D', [line]))
        shape = self.new('IfcProductDefinitionShape', Representations=shapes)
        obj = self.root(cls, name, Name=name, Tag=name, ObjectType=kind,
                        PredefinedType=enum, Representation=shape, **extras)
        m = np.eye(4)
        m[:2,:2] = {'NORTH': ((1,0),(0,1)), 'SOUTH': ((-1,0),(0,-1)),
                    'WEST': ((0,-1),(1,0)), 'EAST': ((0,1),(-1,0))}[facing]
        m[:3,3] = np.asarray(xyz, dtype=float) / 1000.
        placement = edit_object_placement(self.file, product=obj, matrix=m, is_si=True)
        placement.PlacementRelTo = self.storey.ObjectPlacement  # storey = project origin
        self.products.append(obj)
        return obj

    def background(self):
        panel = self.product('RaisedFloor', 'RAF-01', (L/2,W/2,-PANEL/2), (L,W,PANEL))
        self.pset(panel, 'RaisedFloor', TileSize_mm=GRID, Thickness_mm=PANEL,
                  PlenumDepth_mm=-SLAB-PANEL, TopElevation_mm=0)
        for i, x in zip('ABC', (8400,16800,25200)):
            for j, y in enumerate((8400,16800), 1):
                col = self.product('Column', f'COL-{i}{j}', (x,y,H/2), (600,600,H))
                self.pset(col, 'Column', Grid=f'{i}{j}', Width_mm=600, Depth_mm=600, Height_mm=H)
        for i, x in enumerate((600,9000,16800,25200), 1):
            self.equipment('CRAH', f'CRAH-{i:02}', x, 0, 1200, 900, 2000, 'NORTH', None)
        counts = defaultdict(int)
        for i, (row,(cy,face,a,b,end)) in enumerate(ROWS.items(), 1):
            n = u = 0
            sy = cy - CAB_D/2
            for start, sequence in [(1800,a), (11400,b)]:
                x = start
                for bay in sequence:
                    width = 800 if bay == 'N' else 600
                    if bay in 'CN':
                        n += 1
                        counts[bay] += 1
                        self.equipment('Rack', f'RACK-{row}{n:02}', x, sy, width,
                                       CAB_D, CAB_H, face, row, n, bay + '1')
                    elif bay == 'U':
                        u += 1
                        self.equipment('CRAH', f'CRAH-{row}{u:02}', x, sy, width,
                                       CAB_D, CAB_H, face, row)
                    else:
                        assert bay in 'S-'
                    x += width
            assert x == end and u == 3 and n == (22,23,18,23,22,20)[i-1]
            # A-101 note 8 and E-101: align FRONT, not cabinet centrelines.
            self.equipment('PDU', f'PDU-{i:02}', end+1800,
                           sy + (CAB_D-813 if face == 'NORTH' else 0),
                           762, 813, 1959, face, row)
        assert counts == {'C':119,'N':9}
        self.containment()
        self.sprinklers()

    def equipment(self, kind, name, x, y, w, d, h, face, row, index=None, model=None):
        obj = self.product(kind, name, (x+w/2,y+d/2,h/2), (w,d,h), facing=face,
                           accent='273B54' if model=='N1' else None)
        common = dict(Row=row, Facing=face, Tile=tile(x,y), Width_mm=w, Depth_mm=d, Height_mm=h)
        if kind == 'Rack':
            self.pset(obj, 'Rack', **common, RackType=model, Index=index, RU=42,
                      Power_kW=8.0, Load_kg=1363)
        elif kind == 'CRAH':
            self.pset(obj, 'CRAH', **common, InRow=bool(row), Placement='IN_ROW' if row else 'PERIMETER',
                      Capacity_kW=50 if row else 100, Airflow_m3h=9000 if row else 20000,
                      ConnectionDN=50 if row else 100, Service='CHW')
        else:
            self.pset(obj, 'PDU', **common, ServesRow=row, Rating_kVA=225,
                      WorkingClearance_mm=900, DedicatedSpace_mm=1800)

    def containment(self):
        for rows, y in KITS:
            for wing,(x0,x1) in zip('WE',PANELS):
                kit = f'CAC-{rows}-{wing}'
                common = dict(Aisle='CAC-'+rows, Rows=rows, Panel=wing, Width_mm=ROOF_W)
                roof = self.product('ContainmentRoof', kit+'-ROOF',
                                    ((x0+x1)/2,y,CAB_H+ROOF_T/2), (x1-x0, ROOF_W, ROOF_T))
                self.pset(roof, 'Containment', **common, Part='Roof',
                          Underside_mm=CAB_H, Thickness_mm=ROOF_T, Length_mm=x1-x0)
                height = CAB_H+ROOF_T
                for side,x in [('WEST', x0-DOOR_T/2), ('EAST', x1+DOOR_T/2)]:
                    door = self.product('ContainmentDoor', kit+'-DOOR-'+side,
                                        (x,y,height/2), (ROOF_W,DOOR_T,height), facing=side,
                                        OverallHeight=height, OverallWidth=float(ROOF_W))
                    self.pset(door, 'Containment', **common, Part='Door',
                              Thickness_mm=DOOR_T, Height_mm=height)

    def sprinklers(self):
        def head(name, x, y, z, top, aisle=None):
            # Symbol size is not a scheduled fitting size. Assume a 120 mm
            # coordination envelope; low face is the deflector datum.
            obj = self.product('Sprinkler', name, (x,y,(top+z)/2), (120,120,top-z), circular=True)
            self.pset(obj, 'Sprinkler', DeflectorZ_mm=z, InAisle=bool(aisle),
                      Location='IN_AISLE' if aisle else 'CEILING', Aisle=aisle,
                      ClearanceBelow_mm=460, ColumnKeepOutWidth_mm=1500,
                      Relocation=('West one tile per F-101/2' if name=='SP-C-51' else
                                  'South one tile per F-101/2' if name=='SP-C-54' else None))
            self.members['FP'].append(obj)
        for j, y in enumerate(range(1500,W,3000)):
            for i, x in enumerate(range(1500,L,3000)):
                head(f'SP-C-{9*j+i+1:02}', *RELOCATED.get((x,y),(x,y)), DEFLECTOR, H)
        for rows, y in KITS:
            for wing,(a,b) in zip('WE',PANELS):
                for i in range(4):
                    x = a+500 + i*(b-a-1000)/3
                    head(f'SP-{rows}-{wing}{i+1}', x, y, CAB_H-110, CAB_H, 'CAC-'+rows)

    def supports(self, segment, x, y, dx, dy, length, bottom):
        """E-101 electrical note 4. Freestanding under-floor stanchions,
        with end cantilevers no more than half the design interval."""
        n = ceil(length / 1400)
        pitch = length/n
        height = bottom-SLAB
        for i in range(n):
            along = pitch * (i+0.5)
            name = f'SUP-{segment.Name}-{i+1:02}'
            stand = self.product('BuswaySupport', name, (x+along*dx, y+along*dy, SLAB+height/2),
                                 (140,180,height), facing='NORTH' if dx else 'WEST')
            self.pset(stand, 'Support', SupportedSegment=segment.Name, Spacing_mm=pitch,
                      MaxSpacing_mm=1500, BearingElevation_mm=bottom)
            self.root('IfcRelConnectsElements', name, RelatingElement=stand, RelatedElement=segment)

    def network(self, mark, kind, system, w, h, z, low, high):
        """One comb in the west strip. The spine east face is at the row
        start. Butt all branches to it including the west inlet. Use common
        centreline stations for the junctions irrespective of section size.
        """
        spine_x = 1800 - w/2
        south = 1950 if kind == 'CHW' else low
        def run(label, x0, y0, x1, y1, trim0, trim1, serves):
            assert (x1>x0 and y1==y0) or (x1==x0 and y1>y0)
            dx, dy = int(x1>x0), int(y1>y0)
            length = x1-x0 + y1-y0
            body = length - trim0 - trim1
            x, y = x0+dx*trim0, y0+dy*trim0
            mid = body/2 + trim0
            obj = self.product(kind, mark+'-'+label, (x0+mid*dx, y0+mid*dy, z),
                               (body,w,h), facing='NORTH' if dx else 'WEST',
                               axis=(-mid,length-mid), circular=kind=='CHW')
            self.pset(obj, 'Route', Service=kind, System=mark, Serves=serves,
                      Axis='X' if dx else 'Y', Length_mm=length, Width_mm=w, Height_mm=h,
                      StartX_mm=x0, StartY_mm=y0, StartZ_mm=z, EndX_mm=x1, EndY_mm=y1, EndZ_mm=z,
                      Elevation_mm=z, Bottom_mm=z-h/2, Top_mm=z+h/2,
                      Zone='OVERHEAD' if z>0 else 'UNDERFLOOR',
                      NominalWidth_mm=610 if kind=='CableTray' else None,
                      MaxSupportSpacing_mm=1500 if kind=='Busway' else None,
                      OD_mm=114.3 if kind=='CHW' else None,
                      Insulation_mm=25.4 if kind=='CHW' else None)
            if kind == 'CHW':
                self.pset(obj, 'Pipe', Service='CHW', DN=100, Material='Steel',
                          OutsideDiameter_mm=114.3, InsulationThickness_mm=25.4,
                          InsulatedDiameter_mm=165.1, JacketOD_mm=w, PipeCount=2,
                          SupplyElevation_mm=SUPPLY_Z, ReturnElevation_mm=RETURN_Z,
                          JacketGap_mm=RETURN_Z-SUPPLY_Z-w, TotalPipeLength_mm=2*length)
            elif kind == 'Busway':
                self.supports(obj,x,y,dx,dy,body,z-h/2)
            self.members[mark].append(obj)
            self.lengths[mark] += length
            return obj

        spine = run('SPINE',spine_x,south,spine_x,high,-w/2,-w/2,'Distribution')
        feed = run('IN',0,ENTRY,spine_x,ENTRY,0,w/2,'Entry')
        self.root('IfcRelConnectsElements',feed.Name, RelatingElement=feed, RelatedElement=spine)
        # Keep all three in-row CU stations on each pair's branch. The
        # extra extension on EF also allows for the structural voids on F.
        takeoffs = [('AB',low,17500),('CD',ENTRY,17500),('EF',high,18200)]
        if kind=='CHW':
            # South of the dedicated PDU-01 space, far enough east to serve
            # CRAH-04 without crossing a PDU or adding a perimeter riser.
            takeoffs.append(('GALLERY',south,24300))
        for group,y,end in takeoffs:
            branch = run(group,spine_x,y,end,y,w/2,0,group)
            self.root('IfcRelConnectsElements', branch.Name,
                      RelatingElement=spine, RelatedElement=branch)
        self.system(mark,system)

    def system(self, mark, category):
        obj = self.root('IfcDistributionSystem',mark, Name=mark, PredefinedType=category)
        self.root('IfcRelAssignsToGroup',mark, RelatedObjects=self.members[mark], RelatingGroup=obj)

    def build(self):
        self.background()
        self.system('FP','FIREPROTECTION')
        for path in PATHS:
            self.network(*path)
        self.root('IfcRelContainedInSpatialStructure', 'FFL', RelatedElements=self.products,
                  RelatingStructure=self.storey)
        if len({p.Name for p in self.products}) != len(self.products):
            raise ValueError('Duplicate tag')
        return self.file


def main(path):
    hall = Hall()
    model = hall.build()
    log = ifc.validate.json_logger()
    ifc.validate.validate(model, log, express_rules=True)
    if log.statements:
        raise ValueError(log.statements[:3])
    path.parent.mkdir(parents=True, exist_ok=True)
    print('IFC4 / EXPRESS OK |', len(hall.products), 'elements | axis lengths (mm):',
          {key: round(value,2) for key,value in hall.lengths.items()})
    model.write(str(path))


if __name__ == '__main__':
    main(Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().with_name('model.ifc'))
