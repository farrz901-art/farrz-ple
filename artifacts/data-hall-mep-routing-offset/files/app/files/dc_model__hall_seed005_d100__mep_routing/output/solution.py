"""MDC-2026-014 | hall_seed005_d100 | reproducible IFC4 coordination model.

    python solution.py [output/model.ifc]

Inputs are transcribed here. No image, template, path lookup or external
service is needed. X east, Y north, Z up. Design dimensions are mm. Origin:
inside SW corner on finished floor. Local cabinet front is -Y as in 5/A-602.
All the electrical and hydronic routes are in the access plenum (4/A-602).
See reconciliation.json beside the generated IFC for assumptions and checks.
"""
import sys
import json
import uuid
import math
from collections import defaultdict
from pathlib import Path
from itertools import combinations, product
import ifcopenshell as ifc

# A-101 / A-601. '-' = 600 structural omission; SP = spare, not a cabinet.
# Each CA resets X, it is not a constant-width module. E and W limits come
# from the aisle line and the cumulative width respectively.
ROWS = {
    'A': (3000, 1200, 'SOUTH', '4C1 CU 4C1 N1 4C1 CU CA 7C1 SP CU 6C1'),
    'B': (5935, 1070, 'NORTH', '4C2 CU 3C2 2- 2C2 2N2 CU CA 2C2 2- 3C2 CU SP 5C2 2-'),
    'C': (8400, 1200, 'SOUTH', '4C1 CU 3C1 2- 2C1 CU 2C1 CA N1 2- 4C1 SP CU 4C1 2-'),
    'D': (11335, 1070, 'NORTH', '5C2 CU 3C2 2N2 3C2 CU CA 8C2 SP CU 6C2'),
}
PDUS = {'A':23400, 'B':22800, 'C':22400, 'D':24000}  # SW x, front flush
GALLERY = (600,9000,16800,25200)
OUTLINE = [(0,0),(27000,0),(27000,15600),(18600,15600),(18600,24000),(0,24000)]
GRID = (7050,14250,21450)
PANELS = [(1800,6750),(7350,11400),(12600,13950),(14550,21000)]
AISLE = (6470,7800)
COLUMN = 600
SOFFIT = 3050
ENTRY = 12470
# E-101 / M-101 / A-602. Width then height. CHW includes the jacket.
SPEC = {
 'Tray': ('CT-1','IfcCableCarrierSegment','CABLETRAYSEGMENT','COMMUNICATION',683,127,-143.5),
 'Busway': ('BW-1','IfcCableSegment','BUSBARSEGMENT','ELECTRICAL',128,147,-153.5),
 'CHW': ('CHW-1','IfcPipeSegment','RIGIDSEGMENT','CHILLEDWATER',168.3,168.3,-470),
}
# Colour by coordination role, not by occurrence. The panel is translucent
# so all three runs can be inspected from above even in a composite view.
STYLE = {'Rack':('8096B5',0), 'Distributor':('3C5278',0), 'CRAH':('258E83',0),
         'PDU':('F4A647',0), 'Column':('515968',0), 'AccessFloor':('C9D3DD',.74),
         'ContainmentRoof':('9465C6',.56), 'ContainmentDoor':('875CAE',.35),
         'Sprinkler':('BE193B',0), 'Tray':('2961CC',0), 'Busway':('E44334',0),
         'CHW':('08A4C8',0), 'Busway Support':('666F74',0)}


def tile(x,y):
    """A-101 note 3. Cell containing SW corner; A=1, Z=26, AA=27."""
    col = int(x//600)+1
    letters = ''
    while col:
        col,i = divmod(col-1,26)
        letters = chr(65+i)+letters
    return letters + '%02d' % (1+y//600)


def gaps(a,b):
    # Signed face gaps. Positive on a separating axis; negative if overlapping.
    return tuple(max(b[i]-a[i+3], a[i]-b[i+3]) for i in range(3))


def rounded(x):
    return round(x,3)


class Hall:
    def __init__(self):
        self.file = ifc.file(schema='IFC4')
        self.make = self.file.create_entity
        hdr = self.file.header.file_name
        hdr.name = 'hall_seed005_d100.ifc'
        hdr.time_stamp = '2026-07-27T00:00:00'
        hdr.author = ('MEP Coordination',)
        hdr.organization = ('MDC-2026-014',)
        hdr.originating_system = 'Hall coordination / IfcOpenShell'
        self.items, self.bounds, self.kinds, self.styles = {}, {}, {}, {}
        self.routes = defaultdict(list)
        self.segs, self.ports, self.links = {}, defaultdict(list), []
        self.racks, self.cooling, self.power, self.heads = {}, {}, {}, {}
        self.report = {}
        self.structure()

    def root(self,typ,key,**kw):
        g = uuid.uuid5(uuid.NAMESPACE_URL,'MDC-2026-014/'+typ+'/'+key)
        return self.make(typ,GlobalId=ifc.guid.compress(g.hex), **kw)

    def point(self,*xyz):
        return self.make('IfcCartesianPoint',tuple(map(float,xyz)))

    def direction(self,xyz):
        return self.make('IfcDirection',tuple(map(float,xyz)))

    def axes(self,p=(0,0,0),z=(0,0,1),x=(1,0,0)):
        return self.make('IfcAxis2Placement3D',self.point(*p),self.direction(z),self.direction(x))

    def place(self,parent,translation_m=(0,0,0),x=(1,0,0)):
        # Matrix translation convention: metres. Native IFC placement points
        # (unlike the SI argument to an API placement edit) are project units.
        pos = self.axes([round(v*1000,6) for v in translation_m],x=x)
        return self.make('IfcLocalPlacement',parent,pos)

    def structure(self):
        u = self.make('IfcUnitAssignment',Units=[self.make('IfcSIUnit',UnitType=t,Name=n,Prefix=p)
            for t,n,p in [('LENGTHUNIT','METRE','MILLI'),('AREAUNIT','SQUARE_METRE',None),
                          ('VOLUMEUNIT','CUBIC_METRE',None),('PLANEANGLEUNIT','RADIAN',None)]])
        model = self.make('IfcGeometricRepresentationContext',None,'Model',3,1.e-5,self.axes())
        self.body = self.make('IfcGeometricRepresentationSubContext',ContextIdentifier='Body',
                             ContextType='Model',ParentContext=model,TargetView='MODEL_VIEW')
        self.project = self.root('IfcProject','project',Name='MDC-2026-014',
            LongName='Data hall | Equipment and services coordination',RepresentationContexts=[model],UnitsInContext=u)
        parent,pl = self.project,None
        for typ,name in [('IfcSite','Site'),('IfcBuilding','Data centre'),('IfcBuildingStorey','Data Hall | FFL 0')]:
            pl = self.place(pl)
            child = self.root(typ,name,Name=name,ObjectPlacement=pl,CompositionType='ELEMENT')
            self.root('IfcRelAggregates',name,RelatingObject=parent,RelatedObjects=[child])
            parent = child
        self.storey,self.base = parent,pl
        self.storey.Elevation = 0.
        self.props(parent,'Hall',HallId='hall_seed005_d100',Width_mm=27000,Depth_mm=24000,
                   TileSize_mm=600, ClearHeight_mm=2600, Soffit_mm=3050, RaisedFloorHeight_mm=600,
                   EntryX_mm=0,EntryY_mm=ENTRY, Datum='SW internal corner at finished floor')

    def props(self,el,group,**data):
        key = el.GlobalId+'/'+group
        types = {str:'IfcLabel',bool:'IfcBoolean',int:'IfcInteger',float:'IfcReal'}
        vals = [self.make('IfcPropertySingleValue',name,None,self.make(types[type(v)],v),None)
                for name,v in data.items()]
        p = self.root('IfcPropertySet',key,Name='Pset_DCM_'+group,HasProperties=vals)
        self.root('IfcRelDefinesByProperties',key,RelatedObjects=[el],RelatingPropertyDefinition=p)

    def paint(self,solid,role):
        if role not in self.styles:
            rgb,alpha = STYLE[role]
            c = self.make('IfcColourRgb',role,*[int(rgb[i:i+2],16)/255 for i in (0,2,4)])
            shade = self.make('IfcSurfaceStyleShading',c,float(alpha))
            self.styles[role] = self.make('IfcSurfaceStyle',role,'BOTH',[shade])
        self.make('IfcStyledItem',solid,[self.styles[role]],None)

    def solid(self,tag,role,cls,pre,bb,*,north=False,shape='box',colour=None,nodes=(),**kw):
        # All placements are at the footprint centre on the lower face.
        # Body coordinates are local. Even the concave floor has a 2D profile.
        a,b,c,d,e,f = bb
        w,h,t = d-a,e-b,f-c
        assert tag not in self.items and min(w,h,t)>0
        centre = ((a+d)/2,(b+e)/2,c)
        pl = self.place(self.base,tuple(v/1000 for v in centre),(-1,0,0) if north else (1,0,0))
        start = self.axes()
        if shape=='floor':
            path = self.make('IfcPolyline',[self.point(x-centre[0],y-centre[1]) for x,y in OUTLINE+[OUTLINE[0]]])
            prof = self.make('IfcArbitraryClosedProfileDef','AREA','Access panel perimeter',path)
        elif shape=='box':
            prof = self.make('IfcRectangleProfileDef','AREA',None,None,float(w),float(h))
        else:
            if shape=='X':
                start = self.axes((-w/2,0,t/2),(1,0,0),(0,1,0))
                t,w = w,h
            elif shape=='Y':
                start = self.axes((0,-h/2,t/2),(0,1,0),(1,0,0))
                t = h
            prof = self.make('IfcCircleProfileDef','AREA',None,None,float(w/2))
        if nodes:
            # Integral jacketed junction blocks: flat interface to the entire
            # branch disk, not a tangent to a round shell. Extrusions partition
            # ONE straight member, without double-counting its fitting stations.
            pieces=[]
            radius = prof.Radius
            axis = int(shape=='Y')
            run_dir = (0,1,0) if axis else (1,0,0)
            ref = (1,0,0) if axis else (0,1,0)
            square=self.make('IfcRectangleProfileDef','AREA','Junction envelope',None,2*radius,2*radius)
            cur=bb[axis]
            def portion(pf,end):
                nonlocal cur
                length=round(end-cur,6)
                assert length>=0
                if length:
                    origin=[0.,0.,radius]
                    origin[axis]=cur-centre[axis]
                    pos=self.axes(origin,run_dir,ref)
                    pieces.append(self.make('IfcExtrudedAreaSolid',pf,pos,self.direction((0,0,1)),length))
                cur=end
            for coord in sorted(set(nodes)):
                portion(prof,coord-radius)
                portion(square,coord+radius)
            portion(prof,bb[axis+3])
        else:
            pieces=[self.make('IfcExtrudedAreaSolid',prof,start,self.direction((0,0,1)),float(t))]
        for piece in pieces:
            self.paint(piece,colour or role)
        rep = self.make('IfcShapeRepresentation',self.body,'Body','SweptSolid',pieces)
        definition = self.make('IfcProductDefinitionShape',Representations=[rep])
        elem = self.root(cls,tag,Name=tag,Tag=tag,ObjectType=role,PredefinedType=pre,
                         ObjectPlacement=pl,Representation=definition,**kw)
        self.items[tag], self.bounds[tag], self.kinds[tag] = elem,bb,role
        return elem

    def background(self):
        floor = self.solid('Access Floor','AccessFloor','IfcSlab','FLOOR',
                           (0,0,-35,27000,24000,0),shape='floor')
        self.props(floor,'AccessFloor',TileSize_mm=600,Thickness_mm=35,PlenumDepth_mm=565,
                   FinishedFloor_mm=0,SlabTop_mm=-600)
        for i,x in enumerate(GRID):
            for j,y in enumerate(GRID):
                if x>18600 and y>15600:
                    continue
                g = 'ABC'[i]+str(j+1)
                r = COLUMN/2
                el = self.solid('COL-'+g,'Column','IfcColumn','COLUMN',(x-r,y-r,0,x+r,y+r,SOFFIT))
                self.props(el,'Column',Grid=g,Width_mm=COLUMN,Depth_mm=COLUMN,Height_mm=SOFFIT)
        for i,x in enumerate(GALLERY,1):
            self.crah('CRAH-%02d'%i,x,0,1200,900,'NORTH','Perimeter')
        for k,(row,(yc,depth,face,seq)) in enumerate(ROWS.items(),1):
            x,n,u = 1800,0,0
            y = yc-depth/2
            north = face=='NORTH'
            for part in seq.split():
                if part=='CA':
                    self.report.setdefault('cross_aisle_mm',{})[row]=[x,12600]
                    x = 12600
                    continue
                count,bay = (int(part[0]),part[1:]) if part[0].isdigit() else (1,part)
                w = 800 if bay.startswith('N') else 600
                for _ in range(count):
                    if bay=='CU':
                        u += 1
                        self.crah('CRAH-%s%02d'%(row,u),x,y,w,depth,face,row)
                    elif bay not in ('-','SP'):
                        n += 1
                        tag = 'RACK-%s%02d'%(row,n)
                        el = self.solid(tag,'Rack','IfcFurniture','USERDEFINED',
                               (x,y,0,x+w,y+depth,2000),north=north,colour='Distributor' if w==800 else 'Rack')
                        self.racks[tag]=(row,x+w/2,yc)
                        self.props(el,'Rack',RackID=tag,Row=row,Position=n,TypeCode=bay,
                                   RackType=bay,Tile=tile(x,y),Facing=face,Width_mm=w,Depth_mm=depth,
                                   Height_mm=2000,RU=42,Power_kW=8.,Load_kg=1363)
                    x += w
            assert (n,u)==((26,21,20,27)[k-1],3)
            px,py = PDUS[row],y+(depth-813 if north else 0)
            name = 'PDU-%02d'%k
            pdu = self.solid(name,'PDU','IfcElectricDistributionBoard','DISTRIBUTIONBOARD',
                             (px,py,0,px+762,py+813,1959),north=north)
            self.power[name]=row
            self.props(pdu,'PDU',PduID=name,Row=row,ServesRow=row,Rating_kVA=225,Tile=tile(px,py),
                       Width_mm=762,Depth_mm=813,Height_mm=1959,Facing=face,WorkingSpace_mm=900,
                       DedicatedSpace_mm=1800)
        self.containment()
        self.sprinklers()
        self.issued_conflicts()

    def crah(self,tag,x,y,w,d,face,row):
        el = self.solid(tag,'CRAH','IfcUnitaryEquipment','AIRHANDLER',(x,y,0,x+w,y+d,2000),north=face=='NORTH')
        self.cooling[tag]=(row,x+w/2,y+d/2)
        gallery = row=='Perimeter'
        self.props(el,'CRAH',UnitID=tag,Row=row,InRow=not gallery,Location='Perimeter' if gallery else 'InRow',
                   Tile=tile(x,y),Width_mm=w,Depth_mm=d,Height_mm=2000,Facing=face,
                   Capacity_kW=100 if gallery else 50,Airflow_m3h=20000 if gallery else 9000,
                   BranchDN=100 if gallery else 50)

    def containment(self):
        lo,hi = AISLE
        mid = (lo+hi)/2
        for i,(a,b) in enumerate(PANELS,1):
            e = self.solid('CAC-BC-R%02d'%i,'ContainmentRoof','IfcPlate','SHEET',
                           (a,mid-765,2000,b,mid+765,2055.5))
            self.props(e,'Containment',Aisle='BC',Type='Roof',System='CAC-BC',Width_mm=1530,
                       Thickness_mm=55.5,Underside_mm=2000,Length_mm=b-a)
        # Butt the 60 leaves against the panel ends. Column interruptions do
        # not generate additional doors. Door height includes the fascias.
        for i,x in enumerate((1770,11430,12570,21030),1):
            e = self.solid('CAC-BC-D%02d'%i,'ContainmentDoor','IfcDoor','DOOR',
                           (x-30,lo,0,x+30,hi,2055.5),OverallWidth=float(hi-lo),OverallHeight=2055.5,
                           OperationType='NOTDEFINED')
            self.props(e,'Containment',Aisle='BC',Type='Door',System='CAC-BC',Width_mm=hi-lo,
                       Thickness_mm=60,Height_mm=2055.5)

    def sprinklers(self):
        # F-101, including all the displaced heads, not a clipped regular array.
        # A-301 deflector is the BOTTOM of the coordination symbol.
        def head(x,y,level):
            low = level=='InAisle'
            z,top = (1890.,2000.) if low else (SOFFIT-25.4,SOFFIT)
            tag = 'SPK-%03d'%(len(self.heads)+1)
            r = 25.
            obj = self.solid(tag,'Sprinkler','IfcFireSuppressionTerminal','SPRINKLER',
                             (x-r,y-r,z,x+r,y+r,top),shape='Z')
            self.props(obj,'Sprinkler',Location=level,InAisle=low,DeflectorZ_mm=z,
                       DeflectorElevation_mm=z,Clearance_mm=460,Type='Pendent')
            self.heads[tag]=(x,y,z)
        for y in range(1250,24000,2500):
            if y>15600:
                xs = [1250+2500*i for i in range(6)]+[17350]
            else:
                xs = range(1250,27000,2500)
            for x in xs:
                head(x,y+600 if y==13750 and x in (18750,23750,26250) else y,'Ceiling')
        for x in [2300,4275,6250,7850,10900,13275,15050,16866.667,18683.333,20500]:
            head(x,sum(AISLE)/2,'InAisle')
        assert len(self.heads)==104

    def issued_conflicts(self):
        # Preserve plotted positions; document conflicts separately from hard
        # solids. Do not reduce the maintenance envelope to clear the heads.
        keepouts,working = [],[]
        for tag,(x,y,z) in self.heads.items():
            for col,role in self.kinds.items():
                if role!='Column':
                    continue
                a,b,_,c,d,_ = self.bounds[col]
                inset=750-max(abs(x-(a+c)/2),abs(y-(b+d)/2))
                if inset>0:
                    keepouts.append(dict(column=col,head=tag,centre_inset_mm=inset))
        for unit,(row,_,_) in self.cooling.items():
            if row not in ROWS:
                continue
            a,b,z,c,d,h=self.bounds[unit]
            y=d if ROWS[row][2]=='NORTH' else b
            ymin,ymax=(d,d+914) if y==d else (b-914,b)
            box=(a,ymin,z,c,ymax,h)
            for n,bb in self.bounds.items():
                if max(gaps(box,bb))<-.001:
                    working.append(dict(unit=unit,obstruction=n,centre_from_face_mm=abs((bb[1]+bb[4])/2-y),
                                        intruding_height_mm=min(bb[5],h)-max(0,bb[2])))
        self.report['hold_points']={
            'disposition':'Coordination study only. NOT released for fabrication or construction. No approvals supplied.',
            'F-101 detail 2 vs plotted plan':dict(conflicts=keepouts,
                action='FP designer to resolve plotted centres inside 1500 square keep-outs. Maintain plotted layout pending instruction.'),
            'M-101 detail 2 vs F-101 low heads':dict(conflicts=working,checked_depth_mm=914,checked_height_mm=2000,
                action='Full-height clearance fails here. Confirm removal path and permitted envelope with OEM and FP designer; revise heads only on approval.'),
            'E-101 and M-101 entries':'Confirm proposed common opening dimensions and slot centres; only the common datum is dimensioned.',
            'M-101 note 3':'Coordination mains and logical supply/return connections only. Final hydraulic arrangement, operating duty, terminal branch routing and floor penetrations require mechanical design approval.'}

    def run(self,service,a,b,zone):
        # End coordinates are coordination nodes, inclusive of the turn.
        # Priority runs keep their full width. Branch solids are cut to the
        # face, not run through the parent solid. Centreline takeoff is thus
        # independent of which run owns the corner volume.
        prefix = SPEC[service][0]
        name = prefix+'-%02d'%(len(self.routes[service])+1)
        axis = int(a[0]==b[0])
        assert a[1-axis]==b[1-axis] and a!=b
        l,r = sorted([a[axis],b[axis]])
        q = a[1-axis]
        self.segs[name] = (service,axis,l,r,q,zone)
        self.routes[service].append(name)
        return name

    def layout(self):
        # The 565 void cannot stack tray + 300 gap + bus (574). Nest the
        # inner telecom tree in a power return bend around its eastern ends.
        # Feed them on opposite sides of the common riser centre. The chilled
        # ring can cross both in plan, on a lower tier.
        T,B,C = 'Tray','Busway','CHW'
        def h(s,x1,x2,y,label):
            return self.run(s,(x1,y),(x2,y),label)
        def v(s,x,y1,y2,label):
            return self.run(s,(x,y1),(x,y2),label)
        # Priority through members first. No elbows disguised as a single run.
        v(T,1100,5100,ENTRY-360,'West')
        h(T,0,1100,ENTRY-360,'Entry')
        h(T,1100,18550,9300,'CD')
        h(T,1100,18550,5100,'AB')
        v(B,1850,10050,ENTRY+360,'West')
        v(B,19050,4350,10050,'East')
        h(B,0,1850,ENTRY+360,'Entry')
        h(B,1850,19050,10050,'CD')
        h(B,2130,19050,4350,'AB')
        # Single continuous hydronic circuit with two west DN100 legs. The
        # two headers join in the east. Takeoffs extend south to the gallery.
        v(C,1240,2350,ENTRY-150,'Supply / CRAH-01')
        v(C,1540,9510,ENTRY+150,'Return')
        v(C,18580,1660,9510,'East / CRAH-03')
        h(C,0,1240,ENTRY-150,'Supply entry')
        h(C,0,1540,ENTRY+150,'Return entry')
        h(C,1240,18580,4050,'AB')
        h(C,1540,18580,9510,'CD')
        v(C,9600,2350,4050,'CRAH-02')
        h(C,18580,24320,1660,'CRAH-04')
        for name,(s,axis,a,b,q,zone) in self.segs.items():
            _,cls,pre,_,w,ht,z = SPEC[s]
            half = w/2
            limits = [a,b]
            nodes = []
            for other in self.routes[s]:
                if other==name:
                    continue
                _,tax,c,d,u,_ = self.segs[other]
                if tax==axis or not (c<=q<=d and a<=u<=b):
                    continue
                if other in self.items:
                    assert u in (a,b)
                    limits[int(u==b)] += half if u==a else -half
                    if s=='CHW':
                        # Matching square socket envelopes on both sides of
                        # each joint share the same complete interface plane.
                        nodes.append(u+w if u==a else u-w)
                    self.links.append((other,name))
                else:
                    if s=='CHW':
                        nodes.append(u)
                    if q in (c,d) and u in (a,b):
                        limits[int(u==b)] += half if u==b else -half
            lo,hi = limits
            assert hi-lo>w
            bb = (lo,q-half,z-ht/2,hi,q+half,z+ht/2) if axis==0 else (q-half,lo,z-ht/2,q+half,hi,z+ht/2)
            obj = self.solid(name,s,cls,pre,bb,nodes=nodes,shape='XY'[axis] if s=='CHW' else 'box')
            self.props(obj,'Pathway',Service=s,System=SPEC[s][0],Width_mm=w,Height_mm=ht,
                       Zone='Underfloor',Serves=zone,Axis='XY'[axis],Length_mm=b-a,
                       CentrelineZ_mm=z,BottomZ_mm=z-ht/2,TopZ_mm=z+ht/2)
            self.props(obj,'Route',Service=s,StartX_mm=q if axis else a,StartY_mm=a if axis else q,
                       EndX_mm=q if axis else b,EndY_mm=b if axis else q,Elevation_mm=z,
                       Length_mm=b-a,UnderfloorLength_mm=b-a,OverheadLength_mm=0)
            if s=='CHW':
                self.props(obj,'Pipe',Service='CHW',DN=100,OuterDiameter_mm=114.3,
                           Insulation_mm=25.4,InsulatedOD_mm=168.3,Material='Steel')
            if a==0:
                self.tap(name,0,q,'West | '+zone,'Entry')
        for parent,leg in self.links:
            self.junction(parent,leg)
            self.root('IfcRelConnectsElements',parent+'/'+leg,Name='Junction',
                      RelatingElement=self.items[parent],RelatedElement=self.items[leg])
        self.supports()
        self.takeoffs()
        self.systems()

    def supports(self):
        # Short bearing stools on the slab. End offsets <= half a bay; start
        # with a 1.30 m pitch budget and avoid the complete jacket envelope.
        positions = []
        counts = 0
        for name in self.routes['Busway']:
            _,ax,a,b,q,_ = self.segs[name]
            count = math.ceil((b-a)/1300)
            line = []
            for i in range(count):
                nominal = a+(i+.5)*(b-a)/count
                shifts = [0]+[j*k for j in range(25,501,25) for k in (1,-1)]
                for shift in shifts:
                    pos = round(nominal+shift,2)
                    x,y = (q,pos) if ax else (pos,q)
                    top = self.bounds[name][2]
                    bb = (x-45,y-45,-600,x+45,y+45,top)
                    if any(max(gaps(bb,self.bounds[p]))<50 for p in self.routes['CHW']):
                        continue
                    if (line and pos-line[-1]>1450) or not a+60<pos<b-60:
                        continue
                    break
                else:
                    raise ValueError('No unobstructed busway support location')
                line.append(pos)
                counts += 1
                tag = 'BW-ST-%02d'%counts
                stool = self.solid(tag,'Busway Support','IfcBuildingElementProxy','USERDEFINED',bb)
                self.props(stool,'Support',Supports=name,Station_mm=pos-a,Limit_mm=1500)
                self.root('IfcRelConnectsElements',tag,Name='Bearing',RelatingElement=stool,RelatedElement=self.items[name])
            positions.extend([line[0]-a,b-line[-1]]+[r-l for l,r in zip(line,line[1:])])
        self.report['busway_supports']={'count':counts,'max_span_mm':rounded(max(positions))}
        assert max(positions)<=1500

    def junction(self,parent,leg):
        # Opposed port pair at the actual shared face; mate on exact XYZ,
        # not by testing whether two centre lines are merely nearby.
        service,axis,_,_,station,_ = self.segs[parent]
        lateral=1-axis
        b = self.bounds[leg]
        sign=1 if (b[lateral]+b[lateral+3])/2>station else -1
        xyz=[0.,0.,SPEC[service][-1]]
        xyz[axis]=self.segs[leg][4]
        xyz[lateral]=b[lateral+(3 if sign<0 else 0)]
        assert abs(abs(station-xyz[lateral])-SPEC[service][4]/2)<1e-6
        ends=[]
        key=parent+'/'+leg
        for owner,sense in ((parent,sign),(leg,-sign)):
            x,y,z,u,v,_=self.bounds[owner]
            delta=(xyz[0]-(x+u)/2,xyz[1]-(y+v)/2,xyz[2]-z)
            normal=[0,0,0];normal[lateral]=sense
            mount=self.make('IfcLocalPlacement',self.items[owner].ObjectPlacement,self.axes(delta,normal,(0,0,1)))
            kind={'Tray':'CABLECARRIER','Busway':'CABLE','CHW':'PIPE'}[service]
            port=self.root('IfcDistributionPort',key+owner,Name=key+' | '+owner,ObjectType='Junction',
                           PredefinedType=kind,SystemType=SPEC[service][3],ObjectPlacement=mount,FlowDirection='SOURCEANDSINK')
            self.ports[owner].append(port)
            ends.append(port)
        self.root('IfcRelConnectsPorts',key,Name='Coincident interface',RelatingPort=ends[0],RelatedPort=ends[1])

    def tap(self,name,x,y,target,kind='Tap'):
        s = self.segs[name][0]
        el = self.items[name]
        x0,y0,z0,x1,y1,z1 = self.bounds[name]
        ptype = {'CHW':'PIPE','Tray':'CABLECARRIER','Busway':'CABLE'}[s]
        label = '%s %s | %s'%(s,kind,target)
        # Relative to parent, local origin of the port on the top surface.
        trans = ((x-(x0+x1)*.5)/1000,(y-(y0+y1)*.5)/1000,(z1-z0)/1000)
        if kind=='Entry':
            west = self.axes((x-(x0+x1)*.5,y-(y0+y1)*.5,(z1-z0)*.5),(-1,0,0),(0,1,0))
            mount = self.make('IfcLocalPlacement',el.ObjectPlacement,west)
        else:
            mount = self.place(el.ObjectPlacement,trans)
        port = self.root('IfcDistributionPort',label,Name=label,ObjectType=s+' '+kind,
                         ObjectPlacement=mount,FlowDirection='NOTDEFINED',
                         PredefinedType=ptype,SystemType=SPEC[s][3])
        self.ports[name].append(port)
        return port

    def terminal(self,header,x,y,target,side):
        # Functional connectivity at coordination LOD. The coincident main
        # interfaces above are distinct from these remote branch assignments.
        # Do not invent penetrations or claim a closed hydraulic shop model.
        feed=side=='Supply'
        label=target+' '+side
        tap=self.tap(header,x,y,label)
        tap.FlowDirection='SOURCE' if feed else 'SINK'
        owner=self.items[target]
        dn=50 if self.cooling[target][0] in ROWS else 100
        local=self.axes((-110 if feed else 110,0,0),(0,0,-1))
        mount=self.make('IfcLocalPlacement',owner.ObjectPlacement,local)
        port=self.root('IfcDistributionPort',label,Name=label+' | DN'+str(dn),ObjectType='CRAH connection',
                       ObjectPlacement=mount,FlowDirection='SINK' if feed else 'SOURCE',
                       PredefinedType='PIPE',SystemType='CHILLEDWATER')
        self.ports[target].append(port)
        src,sink=(tap,port) if feed else (port,tap)
        self.root('IfcRelConnectsPorts',label,Name='Logical branch | '+label,
                  Description='Terminal run not dimensioned; connection intent only, not a fabricated pipe.',
                  RelatingPort=src,RelatedPort=sink)

    def takeoffs(self):
        # Takeoff schedule only: port locations, not fictitious solid feeders.
        # Offset coincident stations to allow a distinct tap for each consumer.
        for service in SPEC:
            consumers = self.cooling if service=='CHW' else self.racks
            occupied = defaultdict(list)
            for target,(row,x,y) in consumers.items():
                if row in ROWS:
                    label = 'AB' if row in 'AB' else 'CD'
                    name = next(n for n in self.routes[service] if self.segs[n][-1]==label)
                else:
                    name = next(n for n in self.routes[service] if self.segs[n][-1].endswith(target))
                _,ax,a,b,q,_ = self.segs[name]
                box = self.bounds[name]
                if service=='CHW':
                    # Allow a 220 pitch between each pair and keep separate
                    # stations even for opposing units in matching bays.
                    l,r=box[ax]+135,box[ax+3]-135
                    st=min(r,max(l,y if ax else x))
                    choices=[st+k*20 for k in range(-100,101) if l<=st+k*20<=r]
                    def free(v):
                        return all(abs(v-u)>=200 for u in occupied[name])
                    station=min((v for v in choices if free(v-110) and free(v+110)),key=lambda v:abs(v-st))
                    for side,v in [('Supply',station-110),('Return',station+110)]:
                        occupied[name].append(v)
                        self.terminal(name,q if ax else v,v if ax else q,target,side)
                    continue
                l,r = box[ax]+20,box[ax+3]-20
                station = min(r,max(l,y if ax else x))
                for i in range(500):
                    v = station+(-1)**i*((i+1)//2)*60
                    if l<=v<=r and all(abs(v-u)>=50 for u in occupied[name]):
                        break
                else:
                    raise ValueError('Tap spacing')
                occupied[name].append(v)
                self.tap(name,q if ax else v,v if ax else q,target)
        for name,ports in self.ports.items():
            self.root('IfcRelNests',name,RelatingObject=self.items[name],RelatedObjects=ports)

    def systems(self):
        lengths = {}
        for service,names in self.routes.items():
            spec = SPEC[service]
            group = self.root('IfcDistributionSystem',service,Name=spec[0],LongName=service,PredefinedType=spec[3])
            self.root('IfcRelAssignsToGroup',service,RelatedObjects=[self.items[n] for n in names],RelatingGroup=group)
            self.root('IfcRelServicesBuildings',service,RelatingSystem=group,RelatedBuildings=[self.storey])
            length = sum(self.segs[n][3]-self.segs[n][2] for n in names)
            self.props(group,'System',Service=service,UnderfloorLength_mm=length,OverheadLength_mm=0,
                       EntryX_mm=0,EntryY_mm=ENTRY,Elevation_mm=spec[-1])
            lengths[service] = dict(underfloor=length,overhead=0,z=spec[-1])
        self.report['centreline_mm']=lengths

    def check(self):
        for a,b in combinations(self.items,2):
            g = gaps(self.bounds[a],self.bounds[b])
            assert max(g)>=-.001,(a,b,g)
        # Both E-101 services share one feed marker. M-101 likewise
        # dimensions the PAIR, not two identical, colliding pipe axes.
        # Centre both pairs exactly at the common dimension, and verify the
        # actual minimum symmetric opening needed, not a point tolerance.
        centres={}
        for service,names in self.routes.items():
            centres[service]=sorted(self.segs[n][4] for n in names if self.bounds[n][0]==0)
        offsets={}
        for sheet,slots in [('E-101',centres['Tray']+centres['Busway']),('M-101',centres['CHW'])]:
            assert len(slots)==2 and sum(slots)/2==ENTRY
            offsets[sheet]=[u-ENTRY for u in slots]
        entries=[self.bounds[n] for n in self.segs if self.bounds[n][0]==0]
        half=max(abs(b[i]-ENTRY) for b in entries for i in (1,4))
        self.report['entry_setting_out']={'datum_xy_mm':[0,ENTRY],'paired_slot_offsets_mm':offsets,
            'minimum_symmetric_width_mm':2*half,'minimum_z_range_mm':[min(b[2] for b in entries),max(b[5] for b in entries)],
            'status':'Proposed clear envelope of solids only, excluding installation allowances. RFI required, not a drawing tolerance.'}
        coverage = {}
        for s,names in self.routes.items():
            reached = {names[0]}
            for _ in names:
                for n in names:
                    if any(max(gaps(self.bounds[n],self.bounds[k]))<.001 for k in reached):
                        reached.add(n)
            assert reached==set(names)
            assert centres[s]
            for n in names:
                bb = self.bounds[n]
                assert -600<=bb[2]<bb[5]<=-55 and 0<=bb[0]<bb[3]<=27000 and 0<=bb[1]<bb[4]<=15600
            for row,(yc,*_) in ROWS.items():
                boxes = [self.bounds[t] for t,r in self.racks.items() if r[0]==row]
                lo,hi = min(t[0] for t in boxes),max(t[3] for t in boxes)
                # Require the long header to suffice alone, then report the
                # union of ALL eligible longitudinal runs, clipped at row ends.
                spans = sorted((max(lo,self.bounds[n][0]),min(hi,self.bounds[n][3]))
                               for n in names if self.segs[n][1]==0 and abs(self.segs[n][4]-yc)<=2500)
                assert max(v-u for u,v in spans)>=.80*(hi-lo)
                used,tip = 0,lo
                for u,v in spans:
                    used += max(0,v-max(u,tip))
                    tip = max(v,tip)
                coverage[s+' '+row]=rounded(100*used/(hi-lo))
        assert min(coverage.values())>=80
        self.report['row_coverage_percent']=coverage
        reach = {}
        for tag,(_,x,y) in self.cooling.items():
            ds = []
            for n in self.routes['CHW']:
                _,ax,_,_,q,_ = self.segs[n]
                b = self.bounds[n]
                v,t = (y,x) if ax else (x,y)
                ds.append(math.hypot(max(0,b[ax]-v,v-b[ax+3]),t-q))
            reach[tag] = rounded(min(ds))
        assert max(reach.values())<2500
        self.report['crah_to_chw_axis_plan_mm']=reach
        reach3d = {k:rounded(math.hypot(v,1000-SPEC['CHW'][-1])) for k,v in reach.items()}
        assert max(reach3d.values())<2500
        self.report['crah_centre_to_chw_axis_3d_mm']=reach3d
        self.clearances()

    def clearances(self):
        pairs = {}
        for t,b in product(self.routes['Tray'],self.routes['Busway']):
            g = gaps(self.bounds[t],self.bounds[b])
            pairs[t+' : '+b] = dict(axis_gaps_mm=list(map(rounded,g)),separating_gap_mm=rounded(max(g)))
            assert max(g)>=300
        self.report['tray_busway']=pairs
        # All services are below the floor. Report actual overlap in XY only,
        # and use null rather than claiming a clearance for a run not present.
        clear = {}
        for tag,(x,y,z) in self.heads.items():
            values = {}
            for service,names in self.routes.items():
                standoffs = [z-self.bounds[n][5] for n in names if max(gaps(self.bounds[tag],self.bounds[n])[:2])<=0]
                values[service]=rounded(min(standoffs)) if standoffs else None
                assert not standoffs or min(standoffs)>=460
            clear[tag]=values
        self.report['deflector_to_service_vertical_mm']=clear
        distances = {}
        for tag in self.power:
            p = self.bounds[tag]
            distance,n = min((math.hypot(*[max(0,v) for v in gaps(p,self.bounds[k])]),k) for k in self.routes['CHW'])
            top = self.bounds[n][5]
            distances[tag]={'nearest':n,'pipe_below_pdu_top_mm':rounded(p[5]-top),
                            'pipe_below_pdu_base_mm':rounded(p[2]-top),'dedicated_zone_occupied':False}
            assert all(self.bounds[k][5]<p[2] for k in self.routes['CHW'])
        self.report['pdu_to_chw']=distances

    def write(self,path):
        self.background()
        self.layout()
        self.check()
        self.root('IfcRelContainedInSpatialStructure','hall',RelatedElements=list(self.items.values()),
                  RelatingStructure=self.storey)
        self.report['basis']=BASIS
        path.parent.mkdir(exist_ok=True,parents=True)
        path.with_name('reconciliation.json').write_text(json.dumps(self.report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        self.file.write(str(path))

# Note reconciliation: drawing values govern dimensions; the task defines
# the geometric service/reach test, not a hydraulic or load-flow calculation.
BASIS = {
 'issue':'MDC-2026-014 | Issue 2, 2026-07-27, in-row CRAH units added. Dimensions mm unless noted.',
 'status':('Coordination only. No separate element/attribute table was included with the seven images. '
           'IFC4 semantics plus the explicit Rack mapping and DCM sets used; confirm project-specific '
           'import rules and connection/shop details before release.'),
 'A-101':[
   'SW origin, 600 grid; tile denotes cell under SW corner, not a snap for every face. 27000 x 24000 with 8400 x 8400 NE exclusion; no equipment in future area.',
   'First structural centres 7050 both ways, then 7200; retain 150 offset. Eight square columns, 600 plan from tile and structure detail. Omitted bays, not shifted columns.',
   'Row chain 3000 / 2935 / 2465 / 2935 / 12665 to north wall. Set out from SW. Cold nominal 1200 and hot 1800 minimum; retain exact centre chains and scheduled depths.',
   'Continuous rack run limit 16 m: stop at stepped edge of cross-aisle, resume at common x 12600. No spare solids. Keep 1800 west strip for services.',
   'Perimeter cooling starts x 600; steps 8400, 7800 and 8400. Front flush on PDUs. Heavy rack face on cold side.'
 ],
 'A-301':[
   'FFL 0. Access panel 35. Structural top -600, 565 void, 20 min below underside for tray. Pedestals and void not panel solids.',
   'Columns 0 to soffit 3050. Ceiling deflector 25.4 below soffit = 3024.6; 460 clear, maximum service top 2564.6 versus headroom 2600. No overhead runs.',
   'Racks and CRAHs 2000. In-aisle deflector at 1890, 110 under roof; roof 55.5 above 2000.'
 ],
 'A-601':[
   'A/B/C/D counts 26/21/20/27. D05 to AJ05, D10 to AI10, D14 to AH14, D19 to AK19. Bay sequences transcribed including 600 CU, structural omissions and spares.',
   'C1 44 x 600x1200; C2 44 x 600x1070; N1 2 x 800x1200; N2 4 x 800x1070. 42U (44.45 per U, 1867 rounded rail height), external H2000. 8.0 kW, 1363 kg per rack design data, not sizing checks.',
   '4 gallery CRAHs at B01/P01/AC01/AQ01, 1200x900x2000. 12 in-row: 6 at 600x1200 and 6 at 600x1070, H2000. Each gallery unit 100 kW / 20000 m3/h, facing north; each in-row unit 50 kW / 9000 m3/h, per row. Total 1000 kW.',
   '4 PDUs 762x813x1959, 225 kVA; AN05/AM10/AL14/AO19; fronts S/N/S/N and 900 working clearance.'
 ],
 'A-602':[
   'CAC-BC: four 1530 x 55.5 roof panels at underside 2000, split around columns and aisle. Centre on 1330 actual gap, 100 overhang each side. Four 60 x 2055.5 end doors butted outside panel ends.',
   'CT-1 683x127, BW-1 128x147, CHW-1 DN100 OD114.3 plus insulation. Use full outside envelopes. 300 power clearance, 1500 support limit. Vertical budget 425 rounded overhead to head, 545 usable below floor; use lower zone.'
 ],
 'M-101':[
   'Supply + return, 2 x DN100 at west x0 / y12470. Both legs of one connected ring; centres +/-150 in entry. Shared A/B and C/D headers with east link and gallery extensions.',
   'DN100 (NPS 4), bare OD114.3. Minimum insulation 25 on sheet, 25.4 per task. Model full 168.3 jacket OD per M-101, not bare OD or double insulation.',
   '3 consumers per row, 150 kW total per row / DN50 in-row, 4 gallery 400 kW total / DN100. Branch designations on consumers. 914 plan working depth at in-row face. Fixed F-101 low heads over some B/C service areas at 1890, not a full-height equipment removal envelope. Full-face branch interfaces on main junction blocks; paired port links to units indicate logical connectivity only. Final two-pipe branch fit-out and hydraulic checks excluded from proximity scope.',
   'Dedicated space above PDUs: no pipe. All 16 consumers within 2500 plan reach.'
 ],
 'E-101':[
   'Shared feed centre (0,12470). Proposed symmetric slot axes -360 / +360 from the same dimensioned centre. Width not scheduled; separation applies even at entry.',
   '610 nominal ladder coordinated at 683x127; bus 128x147. Maintain 300 on one axis. Support stools at <=1500. 4 x 225 kVA served rows per one-line; no 900 front zone intrusion or CHW in 1800 dedicated zone.'
 ],
 'F-101':[
   '94 ceiling and 10 low pendent heads. Use plotted 2500 typical pitch / 1250 first offsets and all relocations, not a new layout. Plotted points govern model; 1500 column keep-out conflicts reported separately, not cleared. Undimensioned head body represented by 50 diameter coordination symbol.',
   'Sheet coverage table: 1100 / 600 local spacing, 0.7 m2; 4600 max pitch, 20.9 m2 max, 2300 wall criterion. Table not used as universal pitch. Grid reproduced as issued, not hydraulically recertified.',
   '460 clear and task 450 obstruction band unoccupied. Head line provided beneath fixed roof >1200. All pathways <1200 wide and below access floor; no extra heads under floor.'
 ],
 'diagnostic_conventions':[
   'Lengths follow node-to-node axes; corner solids owned once. Signed XYZ face gaps; controlling separation is largest axis gap. Null head value means no run below that head in plan.',
   'Vertical differences use full coordination envelopes. Taps are explicitly positioned IfcDistributionPorts named for consumers. No penetration of intact access floor is implied.',
   '80 percent minimum by union of X projections within 2500 of row centres. Reach in plan, to the service centreline. All tiers referred to FFL.'
 ]
}

if __name__=='__main__':
    Hall().write(Path(sys.argv[1]) if len(sys.argv)>1 else Path('output/model.ifc'))
