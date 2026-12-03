import re, pandas as pd, streamlit as st
from io import BytesIO
from pathlib import Path
st.set_page_config(page_title="Rengy Management Dashboard",layout="wide")
DESIGN_STATUS_COLUMN = 'Initial Design Status'
REG, BANK = 'Partner Region', 'NBFC'
COLS = ['leadCode','leadStage','leadSubStage','loanSubStage',REG,BANK,'Vendor / CP','Present Status','createdAt','Project Value']
INVALID = {'','-','none','nan','null','unknown','n/a','not updated'}
PROJECT = {'netmetering','dispatch','dpr','installation','handover'}
PRE = {'paymentpending','documentspending'}
CREDIT = {'documentssubmitted','logindone','approved','rejected','closelost'}
LOST = {'rejected','closelost'}
NAVY, BLUE, GREEN, ORANGE, RED, GREY = '#102B4E','#1565C0','#198754','#D97706','#B91C1C','#64748B'
BG = {BLUE:'#EAF3FC',GREEN:'#EAF6EE',ORANGE:'#FFF5E5',RED:'#FDECEC',GREY:'#F1F5F9'}

def key(x): return re.sub(r'[^a-z0-9]','',str(x).lower())
def pretty(x): return re.sub(r'(?<=[a-z0-9])(?=[A-Z])',' ',str(x)).replace('_',' ')
def pct(n,d): return 100*n/d if d else 0

def normalize_columns(df):
    d = df.copy()
    expected = COLS + [DESIGN_STATUS_COLUMN, 'Owner Name', 'updatedAt', 'Progress', 'Login Attempts']
    lookup = {key(c): c for c in expected}
    d.columns = [lookup.get(key(c), re.sub(r'\s+', ' ', str(c)).strip()) for c in d.columns]
    if d.columns.duplicated().any():
        raise ValueError(f'Duplicate columns after normalization: {d.columns[d.columns.duplicated()].tolist()}')
    missing = (set(COLS) | {DESIGN_STATUS_COLUMN}) - set(d.columns)
    if missing:
        raise ValueError(f'Missing required columns: {sorted(missing)}. Available columns: {d.columns.tolist()}')
    return d

def prepare(df):
    df = normalize_columns(df)
    missing = (set(COLS) | {DESIGN_STATUS_COLUMN})-set(df.columns)
    if missing: raise ValueError(f'Missing columns: {sorted(missing)}')
    d = df.copy().reset_index(drop=True)
    for c in set(COLS)-{'Project Value','createdAt'}: d[c] = d[c].fillna('').astype(str).str.strip()
    d = d[~d.leadCode.str.lower().isin(INVALID)].copy()
    duplicates = d.leadCode.duplicated().sum()
    if 'updatedAt' in d.columns:
        d['_updated_sort'] = pd.to_datetime(d['updatedAt'],errors='coerce',utc=True)
        d = d.sort_values('_updated_sort',ascending=False,na_position='last')
    d = d.drop_duplicates('leadCode').copy()
    for c in ['leadSubStage','loanSubStage',BANK,REG]:
        d.loc[d[c].str.lower().isin(INVALID),c] = 'Unknown Region' if c==REG else 'Not Updated'
    d['_stage'] = d.leadStage.map(key)
    d['_design_status'] = d[DESIGN_STATUS_COLUMN].map(design_status)
    d['_raw_sub'] = d.leadSubStage
    d['_raw_loan_sub'] = d.loanSubStage
    payment = d['_stage'].eq('payment')
    status = d['Present Status'].str.extract(r'(?im)^\s*Status\s*-\s*([^\r\n]+)', expand=False).str.strip()
    sub = d['Present Status'].str.extract(r'(?im)^\s*Sub-stage\s*-\s*([^\r\n]+)', expand=False).str.strip()
    valid = payment & status.map(key).isin(PRE | CREDIT)
    d.loc[valid,'leadSubStage'] = status[valid]
    valid_sub = payment & sub.notna() & ~sub.fillna('').str.lower().isin(INVALID)
    d.loc[valid_sub,'loanSubStage'] = sub[valid_sub]
    d.loc[d._stage.eq('initialdesign'), 'leadSubStage'] = 'Initial Design Requested'
    d['_sub'] = d.leadSubStage.map(key)
    d['Project Value'] = pd.to_numeric(d['Project Value'].astype(str).str.replace(',','',regex=False),errors='coerce')
    d.loc[d['Project Value'].le(0),'Project Value'] = float('nan')
    d['Vendor / CP'] = d['Vendor / CP'].replace('', 'Unmapped / Direct')
    d['Owner Name'] = d.get('Owner Name', pd.Series('',index=d.index)).fillna('').astype(str)
    return d, duplicates

# Current situation and next action, confirmed business rules.
RULES = {
'sitesurvey': ('Site survey stage.','Complete survey and confirm pricing.'),
'pricingquotation': ('Quotation stage.','Confirm pricing and design requirements.'),
'leaddetails': ('Customer details and electricity bill available.','Complete site survey.'),
'sitesurveycompleted': ('Pricing and vendor margin available.','Push for initial design.'),
'initialdesignrequested': ('Site suitability and design approval pending.','Complete and approve initial design.'),
'quotationexpired': ('Quotation validity expired.','Resolve issues and renew quotation.'),
'paymentpending': ('Initial design available; payment or credit not initiated.','Initiate payment or credit login.'),
'documentspending': ('Customer documents missing.','Collect documents and push for login.'),
'documentssubmitted': ('Documents submitted; waiting for login.','Follow up for Login Done.'),
'logindone': ('Loan application registered.','Clear pending lender requirements.'),
'approved': ('Loan approved; further steps pending.','Complete the pending approval steps below.'),
'rejected': ('Loan application rejected.','Review closure or alternate payment if applicable.'),
'closelost': ('Opportunity lost.','Review closure or alternate payment if applicable.'),
'bankstatementpending': ('NBFC: Additional financial documents may be needed. NPS / Bank: Bank review awaited.','NBFC: Collect required documents. NPS / Bank: Follow up for bank response.'),
'enachpending': ('Customer verification pending.','Complete E-NACH verification.'),
'nachdone': ('Verification completed.','Confirm Full or Partial Approval.'),
'fullapproved': ('Entire requested loan amount approved.','Push for disbursal.'),
'partialapproved': ('Partial loan amount approved.','Push for disbursal.'),
'disbursed': ('Loan money released.','Move to Projects.'),
'notdoable': ('Case cannot proceed.','Review closure or alternate payment if applicable.')}

def rule(s, terminal=False):
    k=key(s)
    if k.startswith('partialapproved'): k='partialapproved'
    if k.startswith('lowcibil'): return 'CIBIL issue recorded.','Review closure or alternate payment if applicable.' if terminal else 'Review recorded status.'
    if k.startswith('writtenoff'): return 'Written-off credit history recorded.','Review closure or alternate payment if applicable.' if terminal else 'Review recorded status.'
    now, action=RULES.get(k,('Status needs clarification.','Confirm correct ROS status.'))
    return now, 'Review closure or alternate payment if applicable.' if terminal else action

RULES.update({'netmetering':('Net metering is in progress.','Check and complete pending net metering work.'),'dispatch':('Project is at the dispatch stage.','Confirm dispatch and delivery.'),'dpr':('DPR requirements are pending.','Complete pending DPR requirements.'),'installation':('Project is at the installation stage.','Confirm installation and testing.'),'handover':('Project is at the handover stage.','Confirm handover and closure.')})

def groups(d,c,order=()):
    rank={k:i for i,k in enumerate(order)}
    return sorted(d.groupby(c,sort=False),key=lambda x:(rank.get(key(x[0]),len(rank)),-len(x[1])))

def value(d): return d['Project Value'].sum(min_count=1)
def money(v):
    if pd.isna(v): return 'N/A'
    if abs(v)>=1e7: return f'INR {v/1e7:,.2f} Cr'
    if abs(v)>=1e5: return f'INR {v/1e5:,.2f} L'
    return f'INR {v:,.0f}'
def financial(d):
    return f'Project Value: {money(value(d))} | Priced: {d["Project Value"].count()}/{len(d)}'

def lenders(d):
    return ' | '.join(f'{n}: {len(g)} ({pct(len(g),len(d)):.1f}%), {money(value(g))}' for n,g in d.groupby(BANK))

def split(d):
    details=d[d._stage=='leaddetails']; survey=d[d._stage=='sitesurvey']; pricing=d[d._stage.isin({'pricingquotation','initialdesign'})]; payment=d[d._stage=='payment']; projects=d[d._stage.isin(PROJECT)]
    pre=payment[payment._sub.isin(PRE)]; credit=payment[payment._sub.isin(CREDIT)]; other=payment[~payment._sub.isin(PRE|CREDIT)]
    unknown=d[~d._stage.isin(PROJECT|{'leaddetails','sitesurvey','pricingquotation','payment','initialdesign'})]
    lost=credit[credit._sub.isin(LOST)]; actionable=len(details)+len(survey)+len(pricing)+len(pd.concat([pre,credit.drop(lost.index)]).loc[lambda x: ~x.loanSubStage.map(key).isin({'notdoable','disbursed'})])
    assert len(d)==len(details)+len(survey)+len(pricing)+len(pre)+len(credit)+len(other)+len(projects)+len(unknown)
    return dict(details=details,survey=survey,pricing=pricing,payment=payment,projects=projects,pre=pre,credit=credit,other=other,unknown=unknown,lost=lost,actionable=actionable)

def design_status(x):
    k=key(x)
    return {'pending':'Pending','rejected':'Rejected','expired':'Expired','generated3ddesign':'Generated 3D Design','manualdesign':'Manual Design'}.get(k, 'Not Updated' if k in {'','nan','none','null','unknown','notupdated','nodesigncycle'} else str(x).strip())

def design_action(status):
    return {'Pending':'Assign / follow up with designer and complete design.', 'Rejected':'Review rejection reason, correct design and resubmit.', 'Expired':'Reconfirm requirements and renew design request.', 'Generated 3D Design':'Confirm approval and move to payment.', 'Manual Design':'Confirm approval and move to payment.'}.get(status,'Verify design status with owner.')


RULES.update({
'paymentpending': ('Initial payment is pending.','Follow up with the customer and complete the payment process.'),
'documentspending': ('Required customer documents are missing.','Collect the documents and push for login.'),
'documentssubmitted': ('Documents have been submitted, but additional documents are required.','Collect the additional documents and push for login.'),
'initialdesignrequested': ('More details are required to confirm project feasibility.','Coordinate with the sales team to obtain the required details.'),
'logindone': ('Loan application registered.','Clear pending lender requirements and push for approval.'),
'approved': ('The loan is approved, but disbursement is pending.','Complete the remaining requirements and push for disbursement.'),
'pushedfordisbursal': ('The loan is one step away from disbursement.','Prioritize and expedite disbursement.'),
'riskbasedapproved': ('The loan is approved under risk-based conditions.','Complete the required checks and expedite disbursement.')})

PATTERNS = {
 'Low CIBIL / credit history': r'low\s+cibil|poor credit history|bureau score|credit score lower|no strong cibil|cibil\s*(?:score\s*)?(?:is\s*)?(?:low|<)|\bntc\b',
 'DPD / overdue / default': r'\bdpds?\b|over\s*due|default|delayed payment|poor repayment history|arrears',
 'Low ABB / banking': r'\babb\b|average bank balance|low banking|banking.{0,25}(?:low|nil|marginal)|marginal banking|few transactions',
 'Written off / settled': r'written.off|write.off|\bwof\b|settled account',
 'Income / EMI / existing loans': r'income|salary|repayment capacity|existing loans|\bemi\b',
 'Electricity bill': r'e.bill|electricity bill',
 'Duplicate / replacement lead': r'duplicate|dedupe|already applied|new\s*lead',
 'Customer decision / contact': r'not interested|not available|not lifting|not ready|not decided|needs? (?:some )?time|not responding|not answering|confirmation pending',
 'Documentation / sales pending': r'document|passbook|address not updated|pending from sales',
 'Cash movement reported': r'(?:move[ds]?|converted)\s+to\s+cash',
 'Lender transfer / relogin': r'mov(?:e|ed|ing)\s+t[oi]\b|re.?login|proceed with nps',
 'Lender policy / system': r'credit policy|internal limit|automatic system|auto rejection|policy criteria|\bbre\b|not eligible|bank offer',
}
def tags(reason):
    found=[k for k,v in PATTERNS.items() if re.search(v,reason,re.I)]
    scores=[int(x) for pair in re.findall(r'(?i)\bcibil\s*(?:score\s*)?(?:of\s*|is\s*|[:=]\s*)?(\d{3})\b|\b(\d{3})\s*cibil\b',reason) for x in pair if x and 300<=int(x)<=900]
    if scores:
        # Numeric score is a reported fact, not a universal lender cutoff.
        for score in sorted(set(scores)):
            label=f'Reported CIBIL: {score//100*100}-{score//100*100+99}'
            if label not in found: found.append(label)
    if 'Cash movement reported' in found and 'Lender transfer / relogin' in found: found.remove('Lender transfer / relogin')
    if len(found)>1 and 'Lender policy / system' in found: found.remove('Lender policy / system')
    return found or ['Other / unspecified' if re.search(r'\w',reason) else 'Reason missing']
def parse(text):
    if pd.isna(text): return []
    out=[]
    for m in re.finditer(r'(?ms)^\s*(\d+)\)\s*\n(.*?)(?=^\s*\d+\)\s*\n|\Z)',str(text)):
        b=m[2]
        def field(name):
            a=re.search(r'(?im)^\s*'+name+r'\s*-\s*([^\r\n]+)',b)
            return a[1].strip() if a else ''
        r=re.search(r'(?ims)^\s*Reason\s*-\s*(.*)',b)
        reason=r[1].strip() if r else ''
        out.append(dict(Attempt=int(m[1]),Lender=field('NBFC').upper() or 'NOT UPDATED',Status=field('Status'),Reason=reason,Date=field('Date'),Tags=tags(reason)))
    return out

def history(d):
    cases=[]; events=[]
    for _,r in d.iterrows():
        a=parse(r.get('Progress','')); reported=pd.to_numeric(r.get('Login Attempts'),errors='coerce')
        n=int(reported) if pd.notna(reported) and reported>=0 and float(reported).is_integer() else len(a) if a else None
        bucket=f'{n} attempts' if n is not None else 'History missing'
        cases.append({'leadCode':r.leadCode,'Attempt group':bucket,'Recorded attempts':n,'Parsed attempts':len(a),'Count mismatch':n is not None and n!=len(a)})
        for e in a: events.append(dict(e,leadCode=r.leadCode,**{'Attempt group':bucket}))
    return pd.DataFrame(cases,columns=['leadCode','Attempt group','Recorded attempts','Parsed attempts','Count mismatch']),pd.DataFrame(events,columns=['Attempt','Lender','Status','Reason','Date','Tags','leadCode','Attempt group'])

def download(d,k):
    cols=[c for c in d if not c.startswith('_') and c not in ['Customer Name','Present Status','Progress','Reason']]
    st.download_button('Download all records in this view (CSV)',d[cols].to_csv(index=False).encode('utf-8-sig'),file_name='summary.csv',key=k,on_click='ignore')

def vendor_breakdown(d,k):
    x=d.assign(**{VENDOR:d[VENDOR].fillna('Unmapped / Direct').replace('', 'Unmapped / Direct')})
    label='Project Count' if len(x) and x['_stage'].isin(PROJECT).all() else 'Lead Count'
    t=x.groupby([VENDOR,REG],dropna=False).agg(**{label:('leadCode','nunique'),'Project Value':('Project Value',lambda v:v.sum(min_count=1))}).reset_index().sort_values([label,VENDOR],ascending=[False,True])
    filtered_table(t,k+'_vendors',height=350)

def record_toggle(d,k):
    if st.checkbox('View Vendor / CP Breakdown',key=k+'_vendor_view'):
        vendor_breakdown(d,k)
    if st.checkbox('View detailed lead records',key=k+'_view'):
        records(d,k+'_records')

def explanation(d,title,den,k,actions=None,show_bank=False,color=BLUE):
    import html
    st.markdown(f'<div style="background:{BG.get(color,"#F1F5F9")};border-left:4px solid {color};padding:12px;border-radius:6px;text-align:center"><b>{html.escape(title)}</b><br><strong style="font-size:22px">{len(d):,} | {pct(len(d),den):.2f}%</strong><br>{financial(d)}</div>',unsafe_allow_html=True)
    if actions:
        st.markdown('**Current:** '+actions[0])
        if actions[1]: st.markdown('**Next:** '+actions[1])
    if show_bank and st.checkbox("View lender breakdown", key=k+"_show_banks"): bank_table(d,k+"_banks")
    record_toggle(d,k)

@st.dialog('Stage explanation',width='large')
def detail(d,title='Lead records',actions=None,kind='',depth=0,den=None):
    den=len(d) if den is None else den
    terminal=kind in LOST
    explanation(d,title,den,'main',actions,kind in CREDIT,RED if terminal else GREEN if kind=='approved' else BLUE)
    if terminal:
        section=st.radio('Detail section',['In-depth Insights','Recorded sub-stages'],horizontal=True,key='terminal_section')
        if section=='In-depth Insights': insights(d,'terminal')
        else:
            for i,(name,g) in enumerate(groups(d,'loanSubStage')):
                explanation(g,pretty(name),len(d),f'term{i}',rule(name,True),True,RED)
    elif kind=='pricing':
        for i,(name,g) in enumerate(groups(d,'leadSubStage',('sitesurveycompleted','initialdesignrequested','quotationexpired'))):
            with st.container(border=True):
                explanation(g,pretty(name),len(d),f'price{i}',None if key(name)=='sitesurveycompleted' else rule(name),False,ORANGE)
                if key(name)=='sitesurveycompleted':
                    n=g['Project Value'].count()
                    st.write(f'Pricing and vendor margin available: {n:,}')
                    st.write(f'Pricing not recorded: {len(g)-n:,}')
                    st.caption('Missing pricing does not confirm dynamic pricing was checked.')
                    st.markdown('**Next:** '+rule(name)[1])
                if key(name)=='initialdesignrequested':
                    for j,(status,h) in enumerate(groups(g,'_design_status')):
                        explanation(h,status,len(g),f'design{i}_{j}',None,False,RED if key(status)=='rejected' else ORANGE if key(status)=='expired' else BLUE)
    elif kind in ('documentssubmitted','logindone','approved'):
        for i,(name,g) in enumerate(groups(d,'loanSubStage',('bankstatementpending','enachpending','nachdone','fullapproved','partialapproved','disbursed'))):
            if name=='Not Updated' and kind=='documentssubmitted': continue
            with st.container(border=True):
                bank_pending=key(name)=='bankstatementpending'
                explanation(g,pretty(name),len(d),f'sub{i}',None if bank_pending else rule(name),not bank_pending,BLUE if kind!='approved' else GREEN)
                if bank_pending:
                    bank=g[g[BANK].map(key).isin({'nps','bank','npsbank'})]
                    for j,(label,h,now,nxt) in enumerate([('NPS / Bank',bank,'Bank review is pending.','Follow up with the bank.'),('Other lenders',g.drop(bank.index),'Additional financial documents may be required.','Confirm and collect the required documents.')]):
                        if len(h): explanation(h,label,len(g),f'bank{i}_{j}',(now,nxt),True)
    elif kind in PROJECT:
        sub_table(d,'_raw_sub','project_sub')
    elif kind=='summary':
        for i,(name,g) in enumerate(groups(d,'leadStage')):
            explanation(g,pretty(name),len(d),f'summary{i}',rule(name))

def indian_number(v, decimals=2):
    if pd.isna(v): return '—'
    sign = '-' if v < 0 else ''
    whole, _, fraction = f'{abs(v):.{decimals}f}'.partition('.')
    tail, head = whole[-3:], whole[:-3]
    parts = []
    while head:
        parts.insert(0, head[-2:]); head = head[:-2]
    return sign + ','.join(parts + [tail]) + ('.' + fraction if decimals else '')


def filtered_table(df, k, **kwargs):
    import json
    from streamlit.components.v1 import html
    data = df.reset_index(drop=True)
    payload = {'cols':list(data.columns), 'rows':json.loads(data.to_json(orient='values',date_format='iso')), 'numeric':[bool(pd.api.types.is_numeric_dtype(data[c])) for c in data], 'total':None,'heatmap':kwargs.get('heatmap',False),'currency':kwargs.get('currency',False)}
    if 'total' in kwargs:
        payload['total'] = [None if pd.isna(kwargs['total'].get(c)) else kwargs['total'].get(c) for c in data.columns]
    encoded=json.dumps(payload,ensure_ascii=True,default=str).replace('<','\\u003c')
    height=kwargs.get('height',min(420,max(155,85+34*len(data))))
    html(LIGHT_TABLE.replace('__PAYLOAD__',encoded).replace('__HEIGHT__',str(height)),height=max(350,height+8),scrolling=False)
    return data

LIGHT_TABLE = r"""<!doctype html><html><head><meta charset="utf-8"><style>
*{box-sizing:border-box}body{margin:0;font:13px Arial,sans-serif;color:#102b4e}button,input,select{font:inherit;color:inherit}button{cursor:pointer;background:white;border:1px solid #cbd5e1;border-radius:4px;padding:5px 9px}button:hover{background:#eaf3fc}.wrap{height:calc(__HEIGHT__px - 34px);overflow:auto;border:1px solid #dce4ee;border-radius:7px}table{border-collapse:separate;border-spacing:0;width:100%;white-space:nowrap}th,td{text-align:center;padding:7px 9px;border-bottom:1px solid #e2e8f0}th{position:sticky;top:0;background:#edf3f9;z-index:1;font-weight:600}th button{padding:1px 5px;margin-left:6px}tr:nth-child(even){background:#f8fafc}tfoot td{background:#eaf3fc;font-weight:bold;position:sticky;bottom:0}.bar{display:flex;align-items:center;gap:7px;height:34px}.bar span{margin-right:auto}.menu{position:fixed;z-index:5;background:white;border:1px solid #b8c7d6;border-radius:7px;box-shadow:0 5px 20px #102b4e30;width:265px;padding:9px;max-height:calc(100vh - 8px);overflow:auto}.menu>*{margin-bottom:5px}.menu>button,.menu>input,.menu>select{display:block;width:100%;text-align:left}.list{max-height:135px;overflow:auto;border:1px solid #dce4ee;padding:4px}.list label{display:flex;gap:6px;align-items:center;padding:3px;overflow-wrap:anywhere}.foot{display:flex;justify-content:flex-end;gap:6px}.primary{background:#1565c0;color:white}.active{color:#1565c0;background:#dbeafe}input,select{padding:5px;border:1px solid #cbd5e1;border-radius:4px;min-width:0}
</style></head><body><div class="wrap"><table><thead></thead><tbody></tbody><tfoot></tfoot></table></div><div class="bar"><span id="count"></span><button id="prev">‹</button><button id="next">›</button><select id="size"><option>25</option><option selected>50</option><option>100</option></select><button id="csv">CSV ↓</button></div><script>
const D=__PAYLOAD__;if(D.heatmap==='pending'){document.querySelector('table').style.cssText='width:100%;table-layout:fixed;min-width:0';const css=document.createElement('style');css.textContent='th,td{white-space:normal!important;overflow-wrap:anywhere;font-size:11px;padding:5px 2px!important}th{background:#d9ead3!important}th button{padding:1px 3px!important}tfoot td{background:#e5edf4!important;font-weight:bold}';document.head.append(css)}const filters=new Map(), unique=new Map();let page=0, size=50, sort=null, menu=null, shown=[];const $=s=>document.querySelector(s), el=(t,p,txt)=>{let e=document.createElement(t);if(txt!==undefined)e.textContent=txt;if(p)p.append(e);return e}, btn=(p,t,f)=>{let b=el('button',p,t);b.onclick=f;return b};const key=v=>v===null||v===''?'(Blanks)':String(v);const fmt=(v,i)=>v==null?'—':D.numeric[i]&&(D.currency||/value|pricing/i.test(D.cols[i]))?Number(v).toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2}):String(v);const cmp=(a,b,i)=>D.numeric[i]&&a!=null&&b!=null?Number(a)-Number(b):key(a).localeCompare(key(b),undefined,{numeric:true});
function passes(v,f,i){if(f.set&&!f.set.has(key(v)))return false;if(!f.op)return true;if(v==null||v==='')return false;let a=D.numeric[i]?Number(v):String(v).toLowerCase(),b=D.numeric[i]?Number(f.arg):f.arg.toLowerCase();switch(f.op){case'eq':return a===b;case'ne':return a!==b;case'gt':return a>b;case'lt':return a<b;case'ge':return a>=b;case'le':return a<=b;case'contains':return a.includes(b);case'notcontains':return !a.includes(b);case'starts':return a.startsWith(b);case'ends':return a.endsWith(b);default:return true}}
function render(){shown=D.rows.filter(r=>[...filters].every(([i,f])=>passes(r[i],f,i)));if(sort)shown.sort((a,b)=>sort.dir*cmp(a[sort.i],b[sort.i],sort.i));page=Math.min(page,Math.max(0,Math.ceil(shown.length/size)-1));let h=$('thead');h.replaceChildren();let tr=el('tr',h);D.cols.forEach((c,i)=>{let th=el('th',tr,c);let b=btn(th,filters.has(i)?'▼':'▾',()=>open(i,b));b.className=filters.has(i)?'active':'';b.title='Filter '+c});let body=$('tbody');body.replaceChildren();for(let r of shown.slice(page*size,(page+1)*size)){let tr=el('tr',body);r.forEach((v,i)=>{let cell=el('td',tr,fmt(v,i));if(D.heatmap&&D.numeric[i]&&v!=null){let max=Math.max(1,...D.rows.map(r=>Number(r[i])||0));cell.style.backgroundColor='rgba(25,135,84,'+(0.05+0.45*Number(v)/max)+')'}})}if(D.heatmap==='pending'){let max=Math.max(1,...D.rows.flatMap(r=>r.slice(1,-1).map(Number)));for(let tr of body.rows){for(let i=1;i<tr.cells.length;i++){let cell=tr.cells[i];cell.style.backgroundColor=i===tr.cells.length-1?'#e5edf4':'rgba(185,28,28,'+(0.04+0.32*Number(cell.textContent)/max)+')';if(i===tr.cells.length-1)cell.style.fontWeight='bold'}}}let foot=$('tfoot');foot.replaceChildren();if(D.total){let tr=el('tr',foot);D.cols.forEach((c,i)=>el('td',tr,i===0?'Total':fmt(shown.some(r=>r[i]!=null)?shown.reduce((a,r)=>a+(Number(r[i])||0),0):null,i)))}$('#count').textContent=`${shown.length.toLocaleString('en-IN')} / ${D.rows.length.toLocaleString('en-IN')} rows`;$('#prev').disabled=page===0;$('#next').disabled=(page+1)*size>=shown.length}
function close(){if(menu)menu.remove();menu=null}function open(i,anchor){close();let m=menu=el('div',document.body);m.className='menu';let rect=anchor.getBoundingClientRect();m.style.left=Math.max(0,Math.min(rect.left,innerWidth-270))+'px';m.style.top='3px';btn(m,'↑ Sort ascending',()=>{sort={i,dir:1};close();render()});btn(m,'↓ Sort descending',()=>{sort={i,dir:-1};close();render()});btn(m,'Clear filter from '+D.cols[i],()=>{filters.delete(i);page=0;close();render()});let f=filters.get(i)||{}, all=unique.get(i);if(!all){all=[...new Set(D.rows.map(r=>key(r[i])))].sort((a,b)=>cmp(a,b,i));unique.set(i,all)}let draft=new Set(f.set||all);let op=el('select',m);for(let [v,t] of [['','No condition'],['eq','Equals'],['ne','Does not equal'],...(D.numeric[i]?[['gt','Greater than'],['ge','Greater or equal'],['lt','Less than'],['le','Less or equal']]:[['contains','Contains'],['notcontains','Does not contain'],['starts','Begins with'],['ends','Ends with']])]){let o=el('option',op,t);o.value=v}op.value=f.op||'';let arg=el('input',m);arg.placeholder='Filter value';arg.value=f.arg||'';arg.style.display=op.value?'block':'none';op.onchange=()=>arg.style.display=op.value?'block':'none';let q=el('input',m);q.placeholder='Search';let list=el('div',m);list.className='list';let visible=[];function draw(){visible=all.filter(v=>v.toLowerCase().includes(q.value.toLowerCase()));list.replaceChildren();let label=el('label',list),master=el('input',label);master.type='checkbox';el('span',label,'(Select All)');let sync=()=>{master.checked=visible.length>0&&visible.every(v=>draft.has(v));master.indeterminate=!master.checked&&visible.some(v=>draft.has(v))};master.onchange=()=>{for(let v of visible)master.checked?draft.add(v):draft.delete(v);draw()};let batch=visible.slice(0,250);for(let v of batch){let l=el('label',list),b=el('input',l);b.type='checkbox';b.checked=draft.has(v);b.onchange=()=>{b.checked?draft.add(v):draft.delete(v);sync()};el('span',l,v)}if(visible.length>250)el('div',list,'First 250 values shown. Search to find more. Select All applies to all matches.');sync()}q.oninput=draw;draw();let foot=el('div',m);foot.className='foot';btn(foot,'OK',()=>{if(op.value&&(!arg.value.trim()||(D.numeric[i]&&!Number.isFinite(Number(arg.value)))))return;if(draft.size===all.length&&!op.value)filters.delete(i);else filters.set(i,{set:draft.size===all.length?null:draft,op:op.value,arg:arg.value});page=0;close();render()}).className='primary';btn(foot,'Cancel',close);q.focus()}
$('#prev').onclick=()=>{page--;render()};$('#next').onclick=()=>{page++;render()};$('#size').onchange=e=>{size=Number(e.target.value);page=0;render()};$('#csv').onclick=()=>{let quote=v=>'"'+String(v??'').replace(/^[=+@-]/,m=>"'"+m).replaceAll('"','""')+'"';let csv=[D.cols,...shown].map(r=>r.map(quote).join(',')).join('\r\n');let u=URL.createObjectURL(new Blob(['\ufeff',csv],{type:'text/csv'}));let a=el('a',document.body);a.href=u;a.download='filtered_records.csv';a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(u),1000)};document.addEventListener('keydown',e=>{if(e.key==='Escape')close()});render();
</script></body></html>"""

def records(d,k):
    cols=[c for c in ['leadCode','Partner Region','leadStage','_raw_sub','_raw_loan_sub','NBFC','Project Value'] if c in d]
    query=st.text_input('Search lead code',key=k+'search')
    if query: d=d[d.leadCode.astype(str).str.contains(query,case=False,regex=False)]
    visible = filtered_table(d[cols].rename(columns={"_raw_sub":"Original lead sub-stage","_raw_loan_sub":"Original loan sub-stage"}), k+'_grid', hide_index=True,use_container_width=True,height=300)
    st.caption('Use CSV ↓ inside the table to export filtered rows. The download below includes all records in this view.')
    download(visible,k+'download')

def sub_table(d,col,k):
    t=d.groupby(col).agg(Leads=('leadCode','nunique'),**{'Project Value':('Project Value',lambda x:x.sum(min_count=1))}).reset_index()
    t['Share %']=(100*t.Leads/max(len(d),1)).round(2)
    if len(d) and d['_stage'].isin(PROJECT).all(): t=t.rename(columns={'Leads':'Projects'})
    t=t.rename(columns={col:'Sub-stage'})
    filtered_table(t,k+"_sub_grid",hide_index=True,use_container_width=True)
    if not t.empty:
        selected=st.selectbox('Sub-stage records',t['Sub-stage'].tolist(),key=k+'select'); record_toggle(d[d[col]==selected],k+'records')

def node(title,d,den,k,color=BLUE,actions=None,solid=False,extra=None,kind=''):
    names={'dpr':'DPR','netmetering':'Net Metering','logindone':'Login Done','documentssubmitted':'Documents Submitted','closelost':'Close Lost','paymentpending':'Payment Pending','documentspending':'Documents Pending'}
    title=names.get(key(title),title.title() if title.islower() else title)
    bg=color if solid else BG.get(color,'#EAF3FC'); fg='white' if solid else color
    label=f"**{title}**  \n**{len(d):,} | {pct(len(d),den):.2f}%**  \nProject Value: {money(value(d))}  \nPriced / Total: {d['Project Value'].count():,} / {len(d):,}"
    st.markdown(f'''<style>.st-key-node_{k} button {{background:{bg}!important;color:{fg}!important;border:1px solid {color}!important;border-radius:10px!important;min-height:106px;padding:10px 5px!important;box-shadow:0 2px 5px #102b4e12;}} .st-key-node_{k} button p {{font-size:13px!important;line-height:1.45!important;margin:0!important;text-align:center;}} .st-key-node_{k} button strong {{font-size:17px!important;}} .st-key-node_{k} button:hover {{box-shadow:0 0 0 2px {color};filter:brightness(.97);}} </style>''',unsafe_allow_html=True)
    with st.container(key='node_'+k):
        if st.button(label,key=k,use_container_width=True,help='Open in-depth insights' if kind in LOST else 'Open stage explanation'):
            detail(d,title,actions,kind or ('summary' if actions is None else ''),den=den)

def connector():
    st.markdown('<svg viewBox="0 0 1000 20" preserveAspectRatio="none" width="100%" height="14"><path d="M500 0 V10 H250 V20 M500 10 H750 V20" fill="none" stroke="#94a3b8" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg>',unsafe_allow_html=True)

def bank_table(d,k):
    if d.empty:return
    t=d.groupby(BANK).agg(Leads=('leadCode','nunique'),**{'Project Value':('Project Value',lambda x:x.sum(min_count=1))}).reset_index(); t['Share %']=(100*t.Leads/len(d)).round(2)
    filtered_table(t,k+"_bank_grid",hide_index=True,use_container_width=True)

def insights(d,k):
    if not st.checkbox("Open in-depth attempt analysis",key=k+"_load"): return
    signature=tuple(zip(d.leadCode,d.get("Progress",pd.Series("",index=d.index)).fillna("").astype(str),d.get("Login Attempts",pd.Series("",index=d.index)).fillna("").astype(str)))
    cached=st.session_state.get("attempt_history_cache")
    if cached is None or cached[0]!=signature:
        cached=(signature,history(d)); st.session_state["attempt_history_cache"]=cached
    c,e=cached[1]
    st.metric('Unique cases',len(d)); st.caption('Recorded applications, not confirmed login events. Missing history is not zero attempts.')
    if c.empty:return
    counts=c.groupby('Attempt group').size(); maximum=max(6,int(c['Recorded attempts'].max()) if c['Recorded attempts'].notna().any() else 0); labels=[f'{i} attempts' for i in range(0 if '0 attempts' in counts else 1,maximum+1)]+['History missing']; t=counts.reindex(labels,fill_value=0).rename('Unique Leads').rename_axis('Attempt group').reset_index(); t['Share %']=(100*t['Unique Leads']/len(c)).round(2)
    filtered_table(t,k+"_attempt_grid",hide_index=True,use_container_width=True)
    st.caption(f'Attempt count / parsed history mismatches: {int(c["Count mismatch"].sum())}')
    b=st.selectbox('Attempt group',t['Attempt group'].tolist(),key=k+'attempt')
    ids=c.loc[c['Attempt group']==b,'leadCode']; h=e[e.leadCode.isin(ids)]
    record_toggle(d[d.leadCode.isin(ids)],k+'group')
    if b=='History missing':
        st.caption('Neither a valid reported attempt count nor a recognizable numbered Progress entry was found. This does not establish zero attempts.')
        audit=d[d.leadCode.isin(ids)].copy(); audit['Progress present']=audit.get('Progress',pd.Series('',index=audit.index)).fillna('').astype(str).str.strip().ne(''); audit['Reported attempts']=audit.get('Login Attempts',pd.Series(index=audit.index,dtype=float)); filtered_table(audit[['leadCode','Reported attempts','Progress present']],k+'_audit')
    if h.empty:st.info('No recorded attempt history in this group.');return
    table=h.groupby('Lender').agg(Cases=('leadCode','nunique'),Events=('leadCode','size')).reset_index()
    filtered_table(table.rename(columns={'Cases':'Unique Leads','Events':'Recorded Occurrences'}),k+"_lender_grid",hide_index=True,use_container_width=True)
    bank=st.selectbox('Lender',['All']+table.Lender.tolist(),key=k+'lender'); h=h if bank=='All' else h[h.Lender==bank]
    record_toggle(d[d.leadCode.isin(h.leadCode)],k+'lender_records')
    filtered_table(h.groupby('Status').size().rename('Recorded Occurrences').reset_index(),k+'_status_grid',hide_index=True)
    # Only rejected or close-lost events contribute to reason counts.
    z=h[h.Status.map(key).isin(LOST)].explode('Tags')
    if z.empty:return
    t=z.groupby('Tags').agg(Cases=('leadCode','nunique'),Events=('leadCode','size')).reset_index().sort_values('Cases',ascending=False)
    filtered_table(t.rename(columns={'Tags':'Reason Category','Cases':'Unique Leads','Events':'Recorded Occurrences'}),k+"_reason_grid",hide_index=True,use_container_width=True)
    st.caption('Multiple reasons may apply to one case. Transfer and cash movement are separate tags, not confirmed credit failures. Score bands are reported values, not eligibility rules.')
    reason=st.selectbox('Reason category',t.Tags.tolist(),key=k+'reason')
    record_toggle(d[d.leadCode.isin(z.loc[z.Tags==reason,'leadCode'])],k+'reasonopen')

def monthly_business(d):
    rows = []
    for month, g in d.groupby('_month', sort=True):
        p = g[g['_stage'].isin(PROJECT)]
        u = g[~g['_stage'].isin(PROJECT)]
        rows.append({'Month': month, 'Leads': len(g), 'Projects': len(p),
                     'Conversion %': pct(len(p), len(g)), 'Project Value': value(g),
                     'Converted Value': value(p) if len(p) else 0.0,
                     'Unconverted Value': value(u) if len(u) else 0.0,
                     'Missing Price': int(g['Project Value'].isna().sum())})
    return pd.DataFrame(rows)


@st.fragment
def monthly_section(d):
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots
    st.divider()
    st.subheader('Monthly Business Performance')
    m = monthly_business(d)
    if m.empty:
        st.info('No leads match the selected filters.')
        return
    cols = ['Month', 'Leads', 'Projects', 'Project Value', 'Converted Value', 'Pending Value']
    table = m.rename(columns={'Unconverted Value': 'Pending Value'})[cols].copy()
    total = {'Month': 'Total', 'Leads': int(table.Leads.sum()), 'Projects': int(table.Projects.sum())}
    for c in cols[3:]:
        total[c] = table[c].sum(min_count=1)
    table = pd.concat([table, pd.DataFrame([total])], ignore_index=True)
    from html import escape
    left, right = st.columns([45, 55], gap='medium')
    panel_height = max(310, 42 * (len(table) + 1))
    def month_label(v):
        try:
            return pd.to_datetime(v, format='%Y-%m').strftime('%b %y')
        except (ValueError, TypeError):
            return str(v)
    with left:
        st.markdown('**Monthly summary · INR**')
        body = table[table.Month != 'Total'].copy()
        body['Month'] = body.Month.map(month_label)
        shown = filtered_table(body, 'monthly_summary_grid', height=panel_height, total=total)
        total = {'Month':'Total', 'Leads':int(shown.Leads.sum()), 'Projects':int(shown.Projects.sum())}
        for c in cols[3:]: total[c] = shown[c].sum(min_count=1)
        table = pd.concat([shown, pd.DataFrame([total])], ignore_index=True)
    with right:
        st.markdown('**Leads, Projects & Conversion — Month-wise**')
        m = m[m.Month.map(month_label).isin(shown.Month)]
        if m.empty:
            st.info('No months match the table filters.')
            return
        plot = m.assign(Label=m.Month.map(month_label), Rate=m['Conversion %']/100)
        order = plot.Label.tolist()
        chart = make_subplots(specs=[[{"secondary_y": True}]])
        for metric, color, position in [('Leads', BLUE, 'top left'), ('Projects', GREEN, 'bottom center')]:
            chart.add_trace(go.Scatter(x=order, y=plot[metric], name=metric,
                mode='lines+markers+text', text=plot[metric].map(lambda v: f'{v:,}'),
                textposition=position, textfont=dict(color=color, size=12),
                line=dict(color=color, width=3), marker=dict(size=8), cliponaxis=False), secondary_y=False)
        chart.add_trace(go.Scatter(x=order, y=plot['Conversion %'], name='Conversion %',
            mode='lines+markers+text', text=plot['Conversion %'].map(lambda v: f'{v:.2f}%'),
            textposition='top right', textfont=dict(color=ORANGE, size=12),
            line=dict(color=ORANGE, width=2.5, dash='dot'),
            marker=dict(size=8, symbol='diamond'), cliponaxis=False,
            hovertemplate='%{x}: %{y:.2f}%<extra>Conversion</extra>'), secondary_y=True)
        ymax = max(1, float(plot[['Leads','Projects']].max().max()) * 1.22)
        chart.update_yaxes(title_text='Leads / Projects', range=[-ymax*.10,ymax], secondary_y=False, gridcolor='#E2E8F0', zeroline=False)
        chart.update_yaxes(title_text='Conversion %', range=[-10,100], ticksuffix='%', tickvals=[0,25,50,75,100], showgrid=False, zeroline=False, secondary_y=True)
        chart.update_xaxes(type='category', categoryorder='array', categoryarray=order, showgrid=False)
        chart.update_layout(height=panel_height, template='plotly_white', margin=dict(l=55,r=65,t=48,b=40),
            legend=dict(orientation='h', x=0, y=1.12), hovermode='x unified',
            paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)', font=dict(size=12))
        st.plotly_chart(chart, use_container_width=True, config={'displaylogo':False})
    st.download_button('Download monthly summary', table.to_csv(index=False).encode('utf-8'), 'Monthly_Business_Performance.csv', 'text/csv', key='monthly_download', on_click='ignore')
    st.caption('Values in INR; pending value includes all unconverted leads with known prices. Months represent lead creation cohorts and current project status. Table header filters update the table totals locally; the graph follows the main dashboard filters.')


@st.cache_data(show_spinner=False, max_entries=4, ttl=600)
def workbook_sheets(content, session_token):
    with pd.ExcelFile(BytesIO(content)) as book:
        return book.sheet_names

@st.cache_data(show_spinner=False, max_entries=4, ttl=600)
def load_master(content, sheet, session_token):
    raw=pd.read_excel(BytesIO(content),sheet_name=sheet)
    d,_=prepare(raw)
    dates=pd.to_datetime(d.createdAt,errors='coerce',utc=True).dt.tz_convert('Asia/Kolkata')
    d['_month']=dates.dt.strftime('%Y-%m').fillna('Unknown date')
    return d

@st.fragment
def render_tree(d):
    q=split(d); early=pd.concat([q['details'],q['survey'],q['pricing']]); near=q['pre']; moved=pd.concat([q['credit'],q['projects']]); review=pd.concat([q['other'],q['unknown']]); notm=pd.concat([early,near])
    _,root,_=st.columns([1,1.4,1]);
    with root: node('Total Leads',d,len(d),'root',NAVY,solid=True)
    connector()
    left,right=st.columns(2)
    with left:
        _,mid,_=st.columns([.2,1,.2]);
        with mid: node('Not Moved to Credit',notm,len(d),'notm',ORANGE,solid=True)
        connector()
    with right:
        _,mid,_=st.columns([.2,1,.2]);
        with mid: node('Moved to Credit',moved,len(d),'moved',BLUE,solid=True)
        connector()
    a,b,c,e=st.columns(4,gap='small')
    with a:
        node('Not Even Close to Credit',early,len(notm),'early',ORANGE)
        node('Lead Details',pd.concat([q['details'],q['survey']]),len(early),'details',ORANGE,rule('leaddetails'))
        node('Pricing & Quotation',q['pricing'],len(early),'pricing',ORANGE,kind='pricing')
    with b:
        node('Near to Credit',near,len(notm),'near',ORANGE)
        for i,(name,g) in enumerate(groups(near,'leadSubStage',('paymentpending','documentspending'))): node(pretty(name),g,len(near),f'pre{i}',ORANGE,rule(name))
    with c:
        node('Credit Cases / Not Converted',q['credit'],len(moved),'credit')
        for i,(name,g) in enumerate(groups(q['credit'],'leadSubStage',('documentssubmitted','logindone','approved','rejected','closelost'))):
            k=key(name); node(pretty(name),g,len(q['credit']),f'credit{i}',RED if k in LOST else GREEN if k=='approved' else BLUE,None if k in LOST else rule(name),kind=k)
    with e:
        node('Converted Projects',q['projects'],len(moved),'projects',GREEN)
        for i,(name,g) in enumerate(groups(q['projects'],'leadStage',('netmetering','dispatch','dpr','installation','handover'))): node(pretty(name),g,len(q['projects']),f'project{i}',GREEN,rule(name),kind=key(name))
    node('Status Review',review,len(d),'review',GREY)
    st.caption('Percentages use the immediate parent. Values exclude missing prices. Moved to Credit retains the combined credit/project reporting definition.')

VENDOR='Vendor / CP'
VENDOR_CATEGORIES=['Super Active','Active','Single Project','Inactive']

def vendor_matrix(d, universe, months):
    def clean(frame):
        x=frame[[VENDOR,REG,'_stage','_month','Project Value']].copy()
        x[VENDOR]=x[VENDOR].astype(str).str.strip().str.replace(r'\s+',' ',regex=True)
        x['_vendor_id']=x[VENDOR].str.casefold()
        return x[~x['_vendor_id'].isin(INVALID | {'unmapped / direct','unmapped','direct'})]
    u=clean(universe); a=clean(d)
    base=u.groupby('_vendor_id',sort=False).agg(**{VENDOR:(VENDOR,'first'),REG:(REG,lambda x:', '.join(sorted(set(x.astype(str)))))})
    a['_project']=a['_stage'].isin(PROJECT)
    a['_converted']=a['Project Value'].where(a['_project'])
    a['_pending']=a['Project Value'].where(~a['_project'])
    a['_missing']=a['Project Value'].isna()
    g=a.groupby('_vendor_id',sort=False)
    counts=g.agg(**{'Total Leads':('_project','size'),'Total Projects':('_project','sum'),'Missing Price':('_missing','sum')})
    t=base.join(counts)
    for c in ['Total Leads','Total Projects','Missing Price']: t[c]=t[c].fillna(0).astype(int)
    regions=g[REG].agg(lambda x:', '.join(sorted(set(x.astype(str)))))
    t[REG]=regions.reindex(t.index).fillna(t[REG])
    n=t['Total Leads']; j=t['Total Projects']
    t['Activity']='Inactive'
    t.loc[n.gt(0),'Activity']='Inactive'; t.loc[j.eq(1),'Activity']='Single Project'; t.loc[j.between(2,10),'Activity']='Active'; t.loc[j.gt(10),'Activity']='Super Active'
    t['Conversion %']=(100*j/n.where(n.ne(0))).round(2)
    for out,src,count in [('Project Value','Project Value',n),('Converted Value','_converted',j),('Pending Value','_pending',n-j)]:
        t[out]=g[src].sum(min_count=1).reindex(t.index).where(count.ne(0),0.)
    monthly=a.groupby(['_vendor_id','_month'])['_project'].agg(['size','sum'])
    for m in months:
        if m in monthly.index.get_level_values(1):
            z=monthly.xs(m,level=1).reindex(t.index).fillna(0).astype(int)
        else: z=pd.DataFrame({'size':0,'sum':0},index=t.index)
        t[m]=[f'{l}/{p}\n{pct(p,l):.1f}%' if l else '0/0\nN/A' for l,p in zip(z['size'],z['sum'])]
    cols=[VENDOR,REG,'Activity',*months,'Total Leads','Total Projects','Conversion %','Project Value','Converted Value','Pending Value','Missing Price']
    return t.loc[t['Total Leads'].gt(0),cols].sort_values(['Total Projects','Total Leads',VENDOR],ascending=[False,False,True]).reset_index(drop=True)

def vendor_filtered_table(df, month_cols):
    import json
    from streamlit.components.v1 import html
    cols=list(df.columns)
    weights={VENDOR:2.4,REG:1.5,'Activity':1.15,'Total Leads':.8,'Total Projects':.8,'Conversion %':.95,'Project Value':1.65,'Converted Value':1.65,'Pending Value':1.65,'Missing Price':.8}
    w=[weights.get(c,.85) for c in cols]
    payload={'cols':cols,'rows':json.loads(df.to_json(orient='values',date_format='iso')),'numeric':[bool(pd.api.types.is_numeric_dtype(df[c])) for c in cols],'total':None,'months':[c in month_cols for c in cols],'widths':[100*x/sum(w) for x in w]}
    encoded=json.dumps(payload,ensure_ascii=True).replace('<','\\u003c')
    template=LIGHT_TABLE.replace('<table><thead>', '<table><colgroup></colgroup><thead>')
    template=template.replace('</style>', VENDOR_TABLE_CSS+'</style>',1)
    template=template.replace('function render(){', VENDOR_TABLE_JS+'\nfunction render(){',1)
    template=template.replace('<div class="wrap">','<div style="height:36px;display:flex;align-items:center;gap:8px"><b>Filter</b><select id="vendorOrder"><option>Projects &amp; Leads</option><option>Projects</option><option>Leads</option></select></div><div class="wrap">',1).replace('calc(__HEIGHT__px - 34px)','calc(__HEIGHT__px - 70px)')
    template=template.replace('if(sort)shown.sort((a,b)=>sort.dir*cmp(a[sort.i],b[sort.i],sort.i));','if(sort)shown.sort((a,b)=>sort.dir*cmp(a[sort.i],b[sort.i],sort.i));else {let p=D.cols.indexOf("Total Projects"),l=D.cols.indexOf("Total Leads"),n=D.cols.indexOf("Vendor / CP"),m=$("#vendorOrder").value;shown.sort((a,b)=>(m==="Leads"?b[l]-a[l]:b[p]-a[p]||(m==="Projects & Leads"?b[l]-a[l]:0))||cmp(a[n],b[n],n));}')
    template=template.replace("$('#prev').onclick","$('#vendorOrder').onchange=()=>{sort=null;page=0;render()};$('#prev').onclick",1)
    template=template.replace("let th=el('th',tr,c);", "let th=el('th',tr);el('span',th,c);")
    template=template.replace("r.forEach((v,i)=>{let cell=el('td',tr,fmt(v,i));if(D.heatmap&&D.numeric[i]&&v!=null){let max=Math.max(1,...D.rows.map(r=>Number(r[i])||0));cell.style.backgroundColor='rgba(25,135,84,'+(0.05+0.45*Number(v)/max)+')'}})", "r.forEach((v,i)=>vendorCell(tr,v,i))")
    template=template.replace('size=50','size=25',1).replace('<option>25</option><option selected>50</option>','<option selected>25</option><option>50</option>')
    template=template.replace("a.download='filtered_records.csv'", "a.download='Vendor_Performance.csv'")
    html(template.replace('__HEIGHT__','720').replace('__PAYLOAD__',encoded),height=728,scrolling=False)

VENDOR_TABLE_CSS = r"""
.wrap{overflow-x:hidden;container-type:inline-size}table{table-layout:fixed;width:100%;white-space:normal;font-size:clamp(8px,.85cqw,12px)}th,td{padding:6px 2px;overflow-wrap:anywhere;vertical-align:middle;border-right:1px solid #e2e8f0;line-height:1.35}th{background:#102b4e;color:white}th span{display:block}th button{margin:3px 0 0;padding:0 5px;color:#102b4e;font-size:10px}td strong,td span{display:block}tr:hover td{background:#eaf3fc}.menu{font-size:13px}
"""
VENDOR_TABLE_JS = r"""
D.widths.forEach(w=>{let c=el('col',$('colgroup'));c.style.width=w+'%'});
function vendorCell(tr,v,i){let td=el('td',tr);if(D.months[i]&&v!=null){let [pair,rate]=String(v).split('\n');el('strong',td,pair);let p=el('span',td,rate||'N/A');let n=parseFloat(rate);p.style.color=Number.isNaN(n)?'#64748b':n>=50?'#198754':n===0?'#b91c1c':'#d97706'}else if(D.cols[i]==='Conversion %'&&v!=null){td.textContent=Number(v).toFixed(2)+'%'}else{td.textContent=fmt(v,i)}}
"""

def vendor_section(t, months):
    from html import escape
    st.divider(); st.subheader('Vendor / CP Performance & Intelligence')
    if t.empty: st.info('No mapped vendors in the selected scope.'); return
    counts=t.Activity.value_counts(); total=len(t)
    colors=[GREEN,BLUE,'#7950A0',ORANGE,GREY]
    descriptions=['11+ projects','2–10 projects','Exactly 1 project','Leads, no projects','No leads or projects']
    cards=st.columns(4)
    for c,cat,color,desc in zip(cards,VENDOR_CATEGORIES,colors,descriptions):
        n=int(counts.get(cat,0))
        with c:
            st.markdown(f'<div style="border:1px solid #dce4ee;border-top:4px solid {color};border-radius:9px;padding:12px 5px;text-align:center;background:{BG.get(color,"#F5F3FA")}"><b style="color:{color}">{escape(cat)}</b><div style="font-size:30px;font-weight:750;color:#102B4E">{n:,}</div><div style="font-size:13px">{pct(n,total):.1f}% of {total:,} vendors</div><div style="font-size:12px;color:#64748B">{desc}</div></div>',unsafe_allow_html=True)
    st.caption('Only vendors with leads in the selected scope are included. Unmapped / Direct leads are excluded.')
    vendor_exploration(t, months)

@st.fragment
def vendor_exploration(t, months):
    st.markdown('**Data exploration**')
    a,b,c=st.columns([2,2,2]);
    with a: category=st.selectbox('Vendor activity',['All vendors',*VENDOR_CATEGORIES],key='vendor_activity')
    with b: query=st.text_input('Search vendor or region',key='vendor_search')
    with c: st.caption('Choose Projects & Leads, Projects or Leads inside the table below.')
    sort='Projects & Leads'
    v=t if category=='All vendors' else t[t.Activity.eq(category)]
    if query: v=v[v[VENDOR].str.contains(query,case=False,regex=False)|v[REG].str.contains(query,case=False,regex=False)]
    order={'Projects & Leads':['Total Projects','Total Leads'], 'Projects':['Total Projects'], 'Leads':['Total Leads']}[sort]
    v=v.sort_values(order+[VENDOR],ascending=[False]*len(order)+[True],na_position='last')
    n=int(v['Total Leads'].sum()); p=int(v['Total Projects'].sum())
    metrics=st.columns(6)
    for c,label,val in zip(metrics,['Vendors','Leads','Projects','Conversion','Total value','Pending value'],[f'{len(v):,}',f'{n:,}',f'{p:,}',f'{pct(p,n):.2f}%' if n else 'N/A',money(v['Project Value'].sum(min_count=1)),money(v['Pending Value'].sum(min_count=1))]): c.metric(label,val)
    st.markdown('**Vendor monthly performance matrix**')
    st.caption('Each month: Leads / Projects and conversion %. Select Single Project to see vendors with exactly one project. Pending value includes all unconverted leads with known prices.')
    labels={m:pd.to_datetime(m,format='%Y-%m').strftime('%b %y') for m in months if re.fullmatch(r'\d{4}-\d{2}',m)}
    display=v.rename(columns=labels)
    vendor_filtered_table(display, set(labels.get(m,m) for m in months))
    st.caption('Column filters and CSV export operate on all matching vendor rows in the browser. KPI cards above follow the data exploration controls, not the table-header filters.')
    st.caption('Vendor identity uses case-insensitive names with normalized spaces; similar spellings are not merged. Multi-region vendors are counted once. Missing prices are not treated as zero.')


def pending_pipeline_matrix(d):
    # Raw operational stages, not the merged family-tree reporting labels.
    labels = {'payment':'Payment','pricingquotation':'Pricing & Quotation',
              'initialdesign':'Pricing & Quotation','leaddetails':'Lead Details','sitesurvey':'Site Survey'}
    order = ['Payment','Pricing & Quotation','Lead Details','Site Survey']
    regions = sorted(d[REG].unique())
    pending = d.loc[d['_stage'].isin(labels), [REG,'_stage']].copy()
    pending['Stage'] = pending['_stage'].map(labels)
    counts = pd.crosstab(pending['Stage'], pending[REG]).reindex(index=order, columns=regions, fill_value=0)
    counts = counts.astype(int)
    counts['Total'] = counts.sum(axis=1)
    assert int(counts['Total'].sum()) == len(pending)
    return counts.rename_axis('Stage').reset_index().rename_axis(None, axis=1)


def pending_pipeline_section(d):
    st.markdown('**Overall Region-wise Pending Pipeline**')
    t = pending_pipeline_matrix(d)
    filtered_table(t, 'pending_pipeline', height=350, heatmap='pending',
                   total={c:None for c in t.columns})
    st.caption('Counts by Partner Region and recorded operational stage. Payment includes all payment sub-stages, including rejected and close lost; this is not an actionable-only pipeline. Initial Design is included in Pricing & Quotation. Converted projects are excluded.')


def regional_matrices(d):
    months=sorted(d['_month'].unique())
    regions=sorted(d[REG].unique())
    p=d[d['_stage'].isin(PROJECT)]
    for title,metric in [('Region-wise Monthly Project Count','count'),('Region-wise Monthly Converted Value (INR)','value')]:
        st.markdown('**'+title+'**')
        g=p.groupby([REG,'_month'])
        series=g.size() if metric=='count' else g['Project Value'].sum(min_count=1)
        index=pd.MultiIndex.from_product([regions,months],names=[REG,'_month'])
        t=series.reindex(index,fill_value=0).unstack().reindex(columns=months)
        t['Total']=t.sum(axis=1,min_count=1)
        t=t.sort_values('Total',ascending=False).reset_index()
        t=t.rename(columns={m:pd.to_datetime(m,format='%Y-%m').strftime('%b %y') for m in months if re.fullmatch(r'\d{4}-\d{2}',m)})
        filtered_table(t,'regional_'+metric,height=350,heatmap=True,total={c:None for c in t.columns},currency=metric=='value')
    st.caption('Partner Region only. Month refers to lead creation; converted value is recorded project value, not collected revenue. Missing prices are excluded.')

def main():
    import uuid
    if "cache_token" not in st.session_state: st.session_state["cache_token"] = uuid.uuid4().hex
    st.sidebar.caption("Build: CONSOLIDATED-FAST-10")
    st.markdown("""<style>
    .block-container {max-width:100%;padding:2rem 1.25rem 1rem;}
    .tree-heading {text-align:center;font-size:15px;line-height:1.4;}
    .tree-count {font-size:20px;font-weight:750;margin:3px 0;}
    .finance {font-size:13px;line-height:1.5;white-space:normal;padding:3px 0;}
    [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] {gap:.35rem;}
    </style>""",unsafe_allow_html=True)
    st.markdown('<div style="background:#102B4E;color:white;border-radius:8px;display:flex;align-items:center;gap:18px;padding:12px 20px"><img style="width:145px;border-radius:5px" src="data:image/webp;base64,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"><strong style="font-size:24px">Lead to Project Intelligence</strong></div>',unsafe_allow_html=True)
    f=st.sidebar.file_uploader('Master Excel',type=['xlsx'])
    if not f: st.info('Upload Rengy_Master_Data.xlsx to begin.');return
    content=f.getvalue()
    token=st.session_state['cache_token']
    import hashlib
    fingerprint=hashlib.sha256(content).hexdigest()
    if st.session_state.get('master_fingerprint') != fingerprint:
        st.session_state['master_fingerprint']=fingerprint
        st.session_state['master_sheets']=workbook_sheets(content,token)
        st.session_state.pop('master_prepared',None)
        st.session_state.pop('presentation_scopes',None)
    sheets=st.session_state['master_sheets']
    sheet=st.sidebar.selectbox('Sheet',sheets)
    cached=st.session_state.get('master_prepared')
    if cached is None or cached[0]!=sheet:
        try: cached=(sheet,load_master(content,sheet,token))
        except ValueError as exc:
            st.error(str(exc)); return
        st.session_state['master_prepared']=cached
    d=cached[1]
    with st.sidebar.form('dashboard_filters'):
        selections={}
        for col in ['_month',REG,'Vendor / CP','Owner Name']:
            opts=sorted(d[col].unique()); selections[col]=st.multiselect(col,opts,key=col)
        show_vendor=st.checkbox('Show vendor intelligence',value=True,key='presentation_vendor')
        st.form_submit_button('Apply dashboard filters')
    for col,selected in selections.items():
        if selected: d=d[d[col].isin(selected)]
    universe=cached[1]
    for col in [REG,VENDOR,"Owner Name"]:
        if selections[col]: universe=universe[universe[col].isin(selections[col])]
    months=sorted(selections["_month"] or universe["_month"].unique().tolist())
    scope=(fingerprint,sheet,tuple((c,tuple(sorted(v))) for c,v in selections.items()))
    cache=st.session_state.setdefault('presentation_scopes',{})
    if scope not in cache:
        if len(cache)>=6: cache.pop(next(iter(cache)))
        cache[scope]=(d,None,months)
    selected, matrix, selected_months=cache[scope]
    render_tree(selected)
    monthly_section(selected)
    pending_pipeline_section(selected)
    regional_matrices(selected)
    if show_vendor:
        if matrix is None:
            matrix=vendor_matrix(d,universe,months)
            cache[scope]=(selected,matrix,selected_months)
        vendor_section(matrix,selected_months)
if __name__=='__main__':main()
