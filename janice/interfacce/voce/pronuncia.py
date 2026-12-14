# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
# Prepara il testo per la voce: toglie i simboli, scrive i numeri in parole, usa il dizionario delle parole inglesi.
import re,os
from num2words import num2words
QUI=os.environ.get('JANICE_CASA',r'C:\Janice-casa')   # il dizionario è della casa, non del codice
MESI='gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre'.split()
MONTHS='January February March April May June July August September October November December'.split()
UNITA={'kg':('chili','kilos'),'g':('grammi','grams'),'gr':('grammi','grams'),'l':('litri','liters'),'ml':('millilitri','milliliters'),'km':('chilometri','kilometers'),'cm':('centimetri','centimeters'),'m':('metri','meters'),'min':('minuti','minutes')}
def n(x,l): return num2words(x,lang=l)
def decimale(s,l):
    """Legge 1.250 / 84,50 (italiano) e 1,250 / 84.50 (inglese)"""
    mig,dec=('.',',') if l=='it' else (',','.')
    if re.fullmatch(r'\d{1,3}(\%s\d{3})+(\%s\d+)?'%(mig,dec),s): s=s.replace(mig,'')
    s=s.replace(dec,'.')
    if s.count('.')>1: return ' '.join(n(int(p),l) for p in s.split('.') if p)
    if '.' not in s: return n(int(s),l)
    a,b=s.split('.'); virg=' virgola ' if l=='it' else ' point '
    return n(int(a),l)+virg+(n(int(b),l) if l=='it' and not b.startswith('0') else ' '.join(n(int(c),l) for c in b))
def prezzo(s,l):
    m=re.fullmatch(r'(.+)[.,](\d{2})',s)
    if not m: return decimale(s,l)+(' euro' if l=='it' else ' euros')
    a=decimale(m[1],l);c=int(m[2])
    return a+(' euro' if l=='it' else ' euros')+((' e ' if l=='it' else ' and ')+n(c,l) if c else '')
def ora(h,m,l):
    h,m=int(h),int(m)
    if h>23 or m>59: return f'{n(h,l)} {n(m,l)}'
    if l=='it': return ('una' if h==1 else 'zero' if h==0 else n(h,l))+(f' e {n(m,l)}' if m else '')
    return n(h,l)+(" o'clock" if not m else (' oh ' if m<10 else ' ')+n(m,l))
def dizionario():
    d={}
    try:
        for r in open(os.path.join(QUI,'dizionario.txt'),encoding='utf-8-sig'):
            if '=' in r and not r.lstrip().startswith('#'):
                a,b=r.split('=',1)
                if a.strip() and b.strip(): d[a.strip().lower()]=b.strip()
    except OSError: pass
    return d
def prepara(t,l='it'):
    i=0 if l=='it' else 1
    t=re.sub(r'[*_#`~|>]+','',t);t=re.sub(r'[\U0001F000-\U0001FAFF☀-➿️]','',t).replace('’',"'")
    t=re.sub(r'\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b',lambda m:m[0] if not(1<=int(m[2])<=12 and 1<=int(m[1])<=31) else (('primo' if l=='it' and int(m[1])==1 else n(int(m[1]),l))+' '+(MESI,MONTHS)[i][int(m[2])-1]+(' '+n(int(m[3]),l) if m[3] else '')),t)
    t=re.sub(r'(?:€\s*(\d[\d.,]*\d|\d))|(?:(\d[\d.,]*\d|\d)\s*(?:€|euro\b|euros\b))',lambda m:prezzo(m[1] or m[2],l),t)
    t=re.sub(r'\b(\d{1,2}):(\d{2})\b',lambda m:ora(m[1],m[2],l),t)
    if l=='it':
        t=re.sub(r"\b([Aa]lle|[Dd]alle|[Oo]re|le) (\d{1,2})\.(\d{2})\b",lambda m:f'{m[1]} {ora(m[2],m[3],l)}',t)
        t=re.sub(r"\b([Aa]ll'|[Dd]all'|[Ll]')1\b",lambda m:m[1]+'una',t)
        t=re.sub(r'\b1[°º]',' primo',t)
    t=re.sub(r'(\d)\s*°\s*C?\b|(\d)\s*°',lambda m:(m[1] or m[2])+(' gradi',' degrees')[i],t)
    t=re.sub(r'(\d)\s*%',lambda m:m[1]+(' per cento',' percent')[i],t)
    t=re.sub(r'(\d)\s*(kg|gr|g|ml|l|km|cm|min|m)\b',lambda m:m[1]+' '+UNITA[m[2]][i],t)
    t=re.sub(r'(\d)\s*[-–]\s*(\d)',lambda m:m[1]+(' o ',' to ')[i]+m[2],t)
    t=re.sub(r'\d+(?:[.,]\d+)*',lambda m:decimale(m[0],l),t)
    if l=='it':
        for a,b in sorted(dizionario().items(),key=lambda x:-len(x[0])):
            t=re.sub(r'(?<![\w-])'+re.escape(a)+r'(?![\w-])',lambda m:b[:1].upper()+b[1:] if m[0][0].isupper() else b,t,flags=re.I)
    return re.sub(r'\s+',' ',t).strip()
if __name__=='__main__':
    import sys;sys.stdout.reconfigure(encoding='utf-8')
    for x in ["L'appuntamento è giovedì 17/12/2026 alle 15:30.","La bolletta è di 84,50 € e scade il 1° gennaio.","Costa 1.250 euro, il 20% in più.","Ci vediamo alle 9.00 o alle 18.45? Servono 200g di farina e 1,5 l di latte.","Ti mando un'Email con il file del **meeting**.","Dieci-15 minuti, anzi 10-15 minuti a 180°C.","All'1 o alle 00:30."]: print(prepara(x))
    for x in ["It's 3:30, and it costs €84.50 or 1,250 euros.","See you on 17/12 at 9:05."]: print(prepara(x,'en'))
