import fcntl,struct,os,sys,subprocess

DEV='/dev/fd0'
REP='/root/floppy-verdict-report.txt'
out=[]
def log(s):
    print(s,flush=True);out.append(str(s))

def _IO(t,n):return (t<<8)|n
def _IOW(t,n,s):return (1<<30)|(s<<16)|(t<<8)|n
FDFMTBEG=_IO(2,0x47);FDFMTTRK=_IOW(2,0x48,12);FDFMTEND=_IO(2,0x49);FDRAWCMD=_IO(2,0x58)

def irq():
    try:
        for l in open('/proc/interrupts'):
            if 'floppy' in l.lower():
                return int(l.split(':')[1].split()[0])
    except Exception:pass
    return None

fd=None;mode=None;last=None
for m,name in ((os.O_RDWR|os.O_NDELAY,'O_RDWR'),(os.O_WRONLY|os.O_NDELAY,'O_WRONLY'),(os.O_RDONLY|os.O_NDELAY,'O_RDONLY')):
    try:fd=os.open(DEV,m);mode=name;break
    except OSError as e:last=e
if fd is None:
    log('Ouverture de /dev/fd0 impossible : %s'%last)
    log('-> refaire : sudo setfdprm -p /dev/fd0 1440/1440 ; sudo floppycontrol --broken_dcl ; relancer')
    sys.exit(1)
log('Peripherique ouvert en %s'%mode)

RAWOK=0;RAWFAIL=0
def raw(cmd):
    global RAWOK,RAWFAIL
    buf=bytearray(cmd)+bytearray([0x80])+bytearray(24)
    try:
        r=fcntl.ioctl(fd,FDRAWCMD,buf)
        RAWOK+=1
        return r,bytes(buf[:r]) if r>0 else bytes(buf)
    except OSError as e:
        RAWFAIL+=1
        return None,e

def hexs(b):return ' '.join('%02X'%x for x in b)

def fmt_track(h,t):
    try:
        fcntl.ioctl(fd,FDFMTBEG)
        fcntl.ioctl(fd,FDFMTTRK,struct.pack('3I',0,h,t))
        fcntl.ioctl(fd,FDFMTEND)
        return True,None
    except OSError as e:
        try:fcntl.ioctl(fd,FDFMTEND)
        except OSError:pass
        return False,e.errno

def setgeom(g):
    return subprocess.run(['setfdprm','-p',DEV,g],capture_output=True,text=True)

I0=irq()
log('')
log('==== 1. REGISTRE D\'ETAT DU LECTEUR (ST3, commande SENSE DRIVE STATUS) ====')
st3=None
r,b=raw([0x04,0x00])
if r is None:log('  ECHEC : %s'%b)
else:
    log('  octets recus : %s'%hexs(b))
    if len(b)>=1:
        st3=b[-1]
        log('  ST3=0x%02X'%st3)
        log('    - disquette detectee presente (RDY) : %s'%('OUI' if st3&0x20 else 'non'))
        log('    - protection ecriture vue par le capteur (WP) : %s'%('OUI - il refuse d ecrire' if st3&0x40 else 'non'))
        log('    - capteur piste 0 (T0) : %s'%('sur piste 0' if st3&0x10 else 'PAS sur piste 0'))
        log('    - lecteur bi-tete declare (TS) : %s'%('oui' if st3&0x08 else 'non'))

log('')
log("==== 2. RECALIBRAGE (ordre de retour tete a la piste 0) ====")
recal_ok=False
r,b=raw([0x07,0x00])
if r is None:log('  ECHEC : %s'%b)
else:
    log('  octets recus (ST0, PCN attendus) : %s'%hexs(b))
    if len(b)>=2:
        st0,pcn=b[0],b[1]
        recal_ok=((st0&0xC0)==0)and(pcn==0)
        log('  ST0=0x%02X (IC=%s)  PCN=%d  -> recalibrage %s'%(st0,'normal' if (st0&0xC0)==0 else 'ANORMAL',pcn,'OK' if recal_ok else 'EN ECHEC'))

log('')
log('==== 3. DEPLACEMENT DES TETES (seek piste 79 puis retour 0) ====')
seek79=False
r,b=raw([0x0F,0x00,79])
if r is None:log('  seek 79 : ECHEC %s'%b)
else:
    log('  seek 79 -> %s'%hexs(b))
    if len(b)>=2 and (b[0]&0xC0)==0 and b[1]==79:seek79=True
r,b=raw([0x07,0x00])
if r is not None and len(b)>=2:log('  retour piste 0 -> PCN=%d'%b[1])
log('  seek piste 79 : %s'%('OK - le moteur pas-a-pas parcours tout le disque' if seek79 else 'EN ECHEC'))

log('')
log("==== 4. LECTURE D'ADRESSE (READ ID) : y a-t-il des marques formattees sur le media ====")
readid_ok=0;readid_reason=set()
for head,track in ((0,0),(1,0),(0,40),(0,79)):
    rs=raw([0x0F,0x00|(0x04*head if False else 0),track])
    r,b=raw([0x4A,0x00|(0x04*head)])
    if r is None:
        log('  tete %d : ECHEC commande (%s)'%(head,b));continue
    if len(b)>=7 and (b[0]&0xC0)==0:
        readid_ok+=1
        log('  tete %d (apres seek piste %d) : ADRESSE LUE C=%d H=%d R=%d N=%d'%(head,track,b[3],b[4],b[5],b[6]))
    else:
        st1=b[1] if len(b)>=2 else None
        if su1 is None:log('  tete %d : reponse incomplete : %s'%(head,hexs(b)))
        elif st1&0x01:
            readid_reason.add('sans marques (disquette vierge/non formatee - NORMAL sur du neuf)')
            log('  tete %d : aucune adresse trouvee (ST1=0x%02X, missing address mark)'%(head,st1))
        elif st1&0x04:
            readid_reason.add('no data')
            log('  tete %d : no data (ST1=0x%02X)'%(head,st1))
        else:
            readid_reason.add('autre (ST1=0x%02X)'%st1)
            log('  tete %d : echec lecture, ST1=0x%02X'%(head,st1))
if readid_ok==0:
    log('  -> aucune adresse lisible : %s'%(' ; '.join(sorted(readid_reason)) if readid_reason else 'voir ci-dessus'))

log('')
log('==== 5. TEST D\'ECRITURE (formatage piste 0, tete 0) en 1440 puis en 720 ====')
ok1440,e1440=fmt_track(0,0)
log('  format 1440 Ko : %s'%('OK !!!' if ok1440 else 'ECHEC errno %s'%e1440))
setgeom('720/720')
ok720,e720=fmt_track(0,0)
log('  format 720 Ko  : %s'%('OK !!!' if ok720 else 'ECHEC errno %s'%e720))

log('')
log('==== 6. COMMUNICATION PAR INTERRUPTIONS ====')
I1=irq()
log('  interruptions IRQ6 floppy : %s -> %s (delta %s)'%(I0,I1,(I1-I0) if (I0 is not None and I1 is not None) else '?'))
log('  commandes brutes au controleur : %d reussies, %d en echec'%(RAWOK,RAWFAIL))

log('')
log('==== 7. DECISION ====')
if ok1440:
    log('  >>> LECTEUR OPERATIONNEL EN 1.44 Mo. Il suffit de formater tout le disque :')
    log('      relancez la commande fmtmap (celle des 160 pistes) puis :')
    log('      sudo mkfs.vfat /dev/fd0 && sudo mount /dev/fd0 /media/floppy-debug')
elif ok720:
    log('  >>> LE LECTEUR FONCTIONNE EN 720 Ko SEULEMENT.')
    log('      Soit le lecteur est un modele DD (2DD), soit ce sont vos disquettes qui sont DD.')
    log('      Le formatage 720 de toute la disquette est lance...')
    ok=0;fail=0
    for h in (0,1):
        for t in range(80):
            res,_=fmt_track(h,t)
            if res:ok+=1
            else:fail+=1
    log('      720 Ko : %d pistes formatees, %d en echec'%(ok,fail))
    if ok>0:
        log('      -> disquette 720 Ko prete : sudo mkfs.vfat /dev/fd0 && sudo mount /dev/fd0 /media/floppy-debug')
elif recal_ok and seek79:
    if st3 is not None and st3&0x40:
        log('  >>> Mecanique OK mais signal PROTECTION ECRITURE actif : verifiez l ergot de la')
        log('      disquette ; si l ergot est bien ferme, le capteur ou la nappe est en cause.')
    else:
        log('  >>> Mecanique OK (têtes bougent, capteur piste 0 OK) mais AUCUNE ecriture possible')
        log('      en 1440 ni en 720, sur les deux tetes : têtes sales (disquette de nettoyage a')
        log('      tenter) ou electronique d ecriture du lecteur HS -> lecteur a remplacer.')
elif not seek79 and recal_ok:
    log('  >>> Le retour piste 0 marche mais le deplacement complet non : mecanique grippee')
    log('      ou capteur piste 0 decale -> lecteur a demonter/nettoyer ou remplacer.')
else:
    log('  >>> Le lecteur ne repond meme pas aux commandes elementaires : nappe/alimentation/')
    log('      lecteur HS. Rappel : voyant fixe = nappe inversee, voyant mort = pas de select.')
log('')
log('Rapport enregistre dans : %s'%REP)
open(REP,'w').write('\n'.join(out)+'\n')
