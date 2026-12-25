package app.kedian.mobile;

import android.content.*;
import android.location.*;
import android.os.*;
import android.Manifest;
import android.content.pm.PackageManager;
import java.util.*;
import java.util.concurrent.*;
import org.json.JSONObject;

final class Locator {
    static boolean permission(Context c){
        return c.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED;
    }
    static JSONObject fix(Context c)throws InterruptedException{
        if(!permission(c))return null;
        LocationManager manager=c.getSystemService(LocationManager.class);
        if(manager==null)return null;
        BlockingQueue<Location> results=new LinkedBlockingQueue<>();
        LocationListener listener=new LocationListener(){
            public void onLocationChanged(Location loc){
                if(loc!=null&&loc.hasAccuracy()&&loc.getAccuracy()<=120 &&
                   Math.abs(SystemClock.elapsedRealtime()-loc.getElapsedRealtimeNanos()/1000000L)<60000)results.offer(loc);
            }
            public void onProviderEnabled(String provider){}
            public void onProviderDisabled(String provider){}
            public void onStatusChanged(String p,int status,Bundle extras){}
        };
        try{
            boolean active=false;
            for(String p:Arrays.asList("fused",LocationManager.GPS_PROVIDER,LocationManager.NETWORK_PROVIDER)){
                try{
                    if(manager.isProviderEnabled(p)){
                        manager.requestLocationUpdates(p,1500,0,listener,Looper.getMainLooper());active=true;
                        listener.onLocationChanged(manager.getLastKnownLocation(p));
                    }
                }catch(SecurityException|IllegalArgumentException ignored){}
            }
            if(!active)return null;
            Location loc=results.poll(18,TimeUnit.SECONDS);
            if(loc==null)return null;
            for(Location l:results)if(l.getAccuracy()<loc.getAccuracy())loc=l;
            return Store.obj("lat",loc.getLatitude(),"lon",loc.getLongitude(),"accuracy",(double)loc.getAccuracy(),"altitude",loc.getAltitude());
        }finally{try{manager.removeUpdates(listener);}catch(RuntimeException ignored){}}
    }
}
