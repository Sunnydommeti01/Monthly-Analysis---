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
    st.download_button('Download summary CSV',d[cols].to_csv(index=False).encode('utf-8-sig'),file_name='summary.csv',key=k)

@st.dialog('Filtered lead records',width='large')
def detail(d):
    cols=[c for c in ['leadCode','Partner Region','leadStage','_raw_sub','_raw_loan_sub','Project Value'] if c in d]
    st.dataframe(d[cols],hide_index=True,use_container_width=True)
    download(d[cols], 'dialog_download')

def node(title,d,den,k,color=BLUE,actions=None,solid=False,extra=None):
    import html
    fg='white' if solid else color
    bg=color if solid else BG.get(color,'#EAF3FC')
    with st.container(key='node_'+k):
        st.markdown(f'<div class="tree-heading" style="color:{fg};background:{bg}"><b>{html.escape(title)}</b><div class="tree-count">{len(d):,} | {pct(len(d),den):.2f}%</div><div>Project Value: {money(value(d))}</div><div>Priced / Total: {d["Project Value"].count()} / {len(d)}</div></div>',unsafe_allow_html=True)
        if actions:
            st.markdown('**Current:** '+actions[0]); st.markdown('**Next:** '+actions[1])
        if extra: extra()
        if st.button('View records',key=k,use_container_width=True): detail(d)
    st.markdown(f'<style>.st-key-node_{k} {{background:{bg};border:1px solid {color};border-radius:7px;padding:10px;}} .st-key-node_{k} p {{font-size:13px;line-height:1.4;}}'+(f'.st-key-node_{k} p {{color:white;}}' if solid else '')+'</style>',unsafe_allow_html=True)

def connector():
    st.markdown('<div class="tree-connector"><svg viewBox="0 0 1000 34" preserveAspectRatio="none" width="100%" height="34"><path d="M500 0 V16 H250 V34 M500 16 H750 V34" fill="none" stroke="#94a3b8" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg></div>',unsafe_allow_html=True)

def stem():
    st.markdown('<div style="height:15px;width:50%;border-right:1px solid #94a3b8;margin-top:-8px;margin-bottom:-8px"></div>',unsafe_allow_html=True)

def bank_table(d,k):
    if d.empty:return
    t=d.groupby(BANK).agg(Leads=('leadCode','nunique'),**{'Project Value':('Project Value',lambda x:x.sum(min_count=1))}).reset_index()
    t['Share %']=(100*t.Leads/len(d)).round(2)
    st.dataframe(t,hide_index=True,use_container_width=True)
    b=st.selectbox('Lender records', ['All']+t[BANK].tolist(),key=k+'bank')
    if b!='All' and st.button('View lender records',key=k+'bankopen'):detail(d[d[BANK]==b])

def stage_nodes(d,den,k):
    order=('paymentpending','documentspending','documentssubmitted','logindone','approved','rejected','closelost')
    for i,(s,g) in enumerate(groups(d,'leadSubStage',order)):
        sk=key(s); terminal=sk in LOST; color=RED if terminal else GREEN if sk=='approved' else ORANGE if sk in PRE else BLUE
        stem()
        def extra():
            if terminal: st.caption('See In-depth Insights →')
            elif sk not in PRE: bank_table(g,k+str(i))
        node(pretty(s),g,den,k+str(i),color,None if terminal else rule(s),extra=extra)
        if sk not in PRE:
            for j,(sub,h) in enumerate(groups(g,'loanSubStage')):
                kk=k+str(i)+'sub'+str(j)
                with st.container(key='indent_'+kk):
                    st.markdown(f'<style>.st-key-indent_{kk} {{margin-left:12px;border-left:2px solid #cbd5e1;padding-left:8px;}}</style>',unsafe_allow_html=True)
                    node(pretty(sub),h,len(g),kk,color,None if terminal else rule(sub),extra=None if terminal else lambda:bank_table(h,kk))

def insights(d,k):
    c,e=history(d)
    st.metric('Unique cases',len(d)); st.caption('Recorded applications, not confirmed login events. Missing history is not zero attempts.')
    if c.empty:return
    t=c.groupby('Attempt group').size().rename('Cases').reset_index(); t['Share %']=(100*t.Cases/len(c)).round(2)
    st.dataframe(t,hide_index=True,use_container_width=True)
    st.caption(f'Attempt count / parsed history mismatches: {int(c["Count mismatch"].sum())}')
    b=st.selectbox('Attempt group',t['Attempt group'].tolist(),key=k+'attempt')
    ids=c.loc[c['Attempt group']==b,'leadCode']; h=e[e.leadCode.isin(ids)]
    if st.button('View cases in group',key=k+'group'):detail(d[d.leadCode.isin(ids)])
    if h.empty:st.info('No recorded attempt history in this group.');return
    table=h.groupby('Lender').agg(Cases=('leadCode','nunique'),Events=('leadCode','size')).reset_index()
    st.dataframe(table,hide_index=True,use_container_width=True)
    bank=st.selectbox('Lender',['All']+table.Lender.tolist(),key=k+'lender'); h=h if bank=='All' else h[h.Lender==bank]
    st.dataframe(h.groupby('Status').size().rename('Events').reset_index(),hide_index=True)
    # Only rejected or close-lost events contribute to reason counts.
    z=h[h.Status.map(key).isin(LOST)].explode('Tags')
    if z.empty:return
    t=z.groupby('Tags').agg(Cases=('leadCode','nunique'),Events=('leadCode','size')).reset_index().sort_values('Cases',ascending=False)
    st.dataframe(t,hide_index=True,use_container_width=True)
    st.caption('Multiple reasons may apply to one case. Transfer and cash movement are separate tags, not confirmed credit failures. Score bands are reported values, not eligibility rules.')
    reason=st.selectbox('Reason category',t.Tags.tolist(),key=k+'reason')
    if st.button('View matching cases',key=k+'reasonopen'):detail(d[d.leadCode.isin(z.loc[z.Tags==reason,'leadCode'])])

def main():
    st.title('Rengy | Lead to Project Intelligence')
    st.markdown("""<style>
    .block-container {max-width: 2200px;padding: 2rem 2rem;}
    .tree-heading {text-align:center;font-size:14px;line-height:1.5;padding:5px;}
    .tree-count {font-size:20px;font-weight:700;margin:4px 0;}
    .tree-connector {height:34px;margin:-8px 0;}
    </style>""",unsafe_allow_html=True)
    f=st.sidebar.file_uploader('Master Excel',type=['xlsx'])
    if not f:st.info('Upload Rengy_Master_Data.xlsx to begin.');return
    sheets=pd.ExcelFile(f).sheet_names
    raw=pd.read_excel(f,sheet_name=st.sidebar.selectbox('Sheet',sheets))
    d,_=prepare(raw); dates=pd.to_datetime(d.createdAt,errors='coerce',utc=True).dt.tz_convert('Asia/Kolkata'); d['_month']=dates.dt.strftime('%Y-%m').fillna('Unknown date')
    for col in ['_month',REG,'Vendor / CP','Owner Name']:
        opts=sorted(d[col].unique()); selected=st.sidebar.multiselect(col,opts,key=col)
        if selected:d=d[d[col].isin(selected)]
    q=split(d); early=pd.concat([q['details'],q['survey'],q['pricing']]); near=q['pre']; moved=pd.concat([q['credit'],q['projects']]); review=pd.concat([q['other'],q['unknown']]); notm=pd.concat([early,near])
    st.caption(f'Leads requiring conversion action: {q["actionable"]:,} | Rejected / Lost: {len(q["lost"]):,} | Projects: {len(q["projects"]):,} | Status Review: {len(review):,}')
    tree, insight_col=st.columns([4.5,1.6],gap='medium')
    with tree:
        _,root,_=st.columns([1,1.5,1])
        with root: node('Total Leads',d,len(d),'root',NAVY,solid=True)
        connector()
        left,right=st.columns(2)
        with left:
            node('Not Moved to Credit',notm,len(d),'notm',ORANGE,solid=True)
            connector()
        with right:
            node('Moved to Credit',moved,len(d),'moved',BLUE,solid=True)
            connector()
        a,b,c,e=st.columns(4,gap='small')
        with a:
            node('Not Even Close to Credit',early,len(notm),'early',ORANGE)
            stem(); node('Lead Details',pd.concat([q['details'],q['survey']]),len(early),'details',ORANGE,rule('leaddetails'))
            stem(); node('Pricing & Quotation',q['pricing'],len(early),'pricing',ORANGE)
            for j,(s,g) in enumerate(groups(q['pricing'],'leadSubStage',('sitesurveycompleted','initialdesignrequested','quotationexpired'))):
                def pricing_extra():
                    priced=g['Project Value'].notna()
                    st.markdown(f'**Current:** Pricing available: {priced.sum():,}  \nPricing not recorded: {(~priced).sum():,}')
                    st.caption('Missing pricing does not confirm that dynamic pricing was checked.')
                    st.markdown('**Next:** '+rule(s)[1])
                stem(); node(pretty(s),g,len(q['pricing']),'price'+str(j),RED if key(s)=='quotationexpired' else ORANGE,None if key(s)=='sitesurveycompleted' else rule(s),extra=pricing_extra if key(s)=='sitesurveycompleted' else None)
                if key(s)=='initialdesignrequested':
                    for z,(name,h) in enumerate(groups(g,'_design_status')):node(name,h,len(g),f'design{j}_{z}',RED if key(name)=='rejected' else ORANGE if key(name)=='expired' else BLUE)
        with b:
            node('Near to Credit',near,len(notm),'near',ORANGE);stage_nodes(near,len(near),'pre')
        with c:
            node('Credit Cases / Not Converted',q['credit'],len(moved),'credit');stage_nodes(q['credit'],len(q['credit']),'creditstage')
        with e:
            node('Converted Projects',q['projects'],len(moved),'projects',GREEN)
            project_actions={'netmetering':('Net metering is pending.','Complete pending net metering requirements.'),'dispatch':('Dispatch is pending.','Confirm dispatch and delivery.'),'dpr':('DPR is pending.','Complete pending DPR requirements.'),'installation':('Installation is pending.','Confirm installation and testing.'),'handover':('Project handover stage.','Confirm handover and closure.')}
            for j,(s,g) in enumerate(groups(q['projects'],'leadStage',('netmetering','dispatch','dpr','installation','handover'))):
                stem();node(pretty(s),g,len(q['projects']),'project'+str(j),GREEN,project_actions.get(key(s)))
    with insight_col:
        st.subheader('In-depth Insights'); t1,t2=st.tabs(['Rejected','Close Lost'])
        with t1:insights(q['credit'][q['credit']._sub=='rejected'],'reject')
        with t2:insights(q['credit'][q['credit']._sub=='closelost'],'lost')
    node('Status Review',review,len(d),'review',GREY)
    st.caption('Moved to Credit retains the existing combined credit/project reporting definition; cash and credit conversions are not separately verified. Percentages use the immediate parent. Values exclude missing prices.')
if __name__=='__main__':main()
