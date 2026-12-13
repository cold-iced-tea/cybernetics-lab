import sys,re,html
from html.parser import HTMLParser
class P(HTMLParser):
    def __init__(s): super().__init__(); s.o=[]; s.on=False; s.skip=0
    def handle_starttag(s,t,a):
        if t=='main': s.on=True
        if t in('script','style'): s.skip+=1
        if t in('p','li','h1','h2','h3','pre','tr','br'): s.o.append('\n')
        if t in('h1','h2','h3'): s.o.append('## ')
    def handle_endtag(s,t):
        if t=='main': s.on=False
        if t in('script','style'): s.skip-=1
    def handle_data(s,d):
        if s.on and not s.skip: s.o.append(d)
p=P(); p.feed(open(sys.argv[1]).read()); t=''.join(p.o); print(re.sub(r'\n{3,}','\n\n',t))
